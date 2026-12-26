/**
 * Algorise PeopleOS - Unified Controller for All Attendance & Payroll Modules
 * Powers all 11 Attendance pages (non-CCTV) and 9 Payroll subpages with 100% live persistent calculations.
 */

const AlgorisePages = (function() {
  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtInr(num) {
    const n = Number(num || 0);
    return '₹' + n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function downloadFile(filename, content, mime) {
    const blob = new Blob([content], { type: mime || 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function toast(msg, type) {
    let box = document.getElementById('algorisePageToast');
    if (!box) {
      box = document.createElement('div');
      box.id = 'algorisePageToast';
      box.style.cssText = 'position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:99999;padding:10px 16px;border-radius:10px;font-weight:600;font-size:13px;color:#fff;max-width:92vw;text-align:center;box-shadow:0 10px 25px rgba(0,0,0,0.22);transition:opacity .2s;';
      document.body.appendChild(box);
    }
    box.style.background = type === 'danger' ? '#dc2626' : type === 'warning' ? '#d97706' : '#0f766e';
    box.textContent = msg;
    box.style.opacity = '1';
    clearTimeout(box._t);
    box._t = setTimeout(() => { box.style.opacity = '0'; }, 3500);
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    const content = el.querySelector('.modal-content');
    if (content) content.style.backgroundColor = '#ffffff';
    if (typeof bootstrap !== 'undefined' && bootstrap.Modal) {
      bootstrap.Modal.getOrCreateInstance(el).show();
    } else {
      el.classList.add('show');
      el.style.display = 'block';
      el.style.background = 'rgba(15,23,42,0.55)';
    }
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    if (typeof bootstrap !== 'undefined' && bootstrap.Modal) {
      const inst = bootstrap.Modal.getInstance(el);
      if (inst) inst.hide();
    } else {
      el.classList.remove('show');
      el.style.display = 'none';
    }
  }

  function shiftOptionsHtml(selectedVal, includeAll) {
    const base = (window.AlgoriseAttendance && AlgoriseAttendance.getShifts)
      ? AlgoriseAttendance.getShifts().map(s => s.name)
      : [
        'Day Shift A (General Production)',
        'Night Shift B (RBC & Jet Dyeing)',
        'General Admin Shift',
        'Rotational Utility Shift (Boiler/RO)'
      ];
    const list = base.slice();
    if (selectedVal && selectedVal !== 'ALL' && !list.includes(selectedVal)) list.unshift(selectedVal);
    return (includeAll ? '<option value="ALL">All Shifts</option>' : '') +
      list.map(s => `<option value="${esc(s)}" ${selectedVal === s ? 'selected' : ''}>${esc(s)}</option>`).join('');
  }

  function rerenderPreservingFocus(renderFn) {
    const active = document.activeElement;
    const id = active && active.id ? active.id : '';
    const start = (active && typeof active.selectionStart === 'number') ? active.selectionStart : null;
    const end = (active && typeof active.selectionEnd === 'number') ? active.selectionEnd : null;
    renderFn();
    if (id) {
      const next = document.getElementById(id);
      if (next) {
        try {
          next.focus();
          if (start !== null && typeof next.setSelectionRange === 'function') {
            next.setSelectionRange(start, end === null ? start : end);
          }
        } catch (e) {}
      }
    }
  }

  function deptOptionsHtml(includeAll) {
    const depts = (window.AlgoriseAttendance && AlgoriseAttendance.getWorkOptions && AlgoriseAttendance.getWorkOptions().departments)
      || ['RO PLANT', 'MAINTENANCE', 'SPOTTING', 'FOLDING', 'GREY LOADING', 'DYEING DEPT (RBC)', 'LABOUR', 'DRUM', 'JET', 'WASHING', 'BOILER & UTILITY', 'ADMINISTRATION'];
    return (includeAll ? '<option value="ALL">All Departments (10+ Units)</option>' : '') +
      depts.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('');
  }

  function designationOptionsHtml(selectedVal) {
    const baseList = (window.AlgoriseAttendance && AlgoriseAttendance.getWorkOptions && AlgoriseAttendance.getWorkOptions().designations) || [
      'Machine Operator', 'Senior Master', 'Jet Operator', 'Jet Dyeing Master', 'RBC Dyeing Operator',
      'Drum Operator', 'Folding Master', 'Senior Folder', 'Folding Dress Helper', 'Dyeing Helper',
      'Color Mixer', 'Dock Loader', 'Beam Loader Lead', 'Wash Range Operator', 'Boiler Attendant',
      'Maintenance Lead', 'Section Incharge', 'Department Head', 'Managing Director',
      'Shift Supervisor', 'Quality Checker', 'Timekeeper / HR Clerk', 'Accounts / Office Clerk',
      'Material Handler', 'Helper'
    ];
    const list = baseList.slice();
    if (selectedVal && !list.includes(selectedVal)) list.unshift(selectedVal);
    return list.map(d => `<option value="${esc(d)}" ${selectedVal === d ? 'selected' : ''}>${esc(d)}</option>`).join('');
  }

  function workSelectOptionsHtml(selectedVal) {
    const workOpts = (window.AlgoriseAttendance && AlgoriseAttendance.getWorkOptions)
      ? AlgoriseAttendance.getWorkOptions()
      : {
        machines: ['Jet Dyeing #1', 'Jet Dyeing #2', 'RBC Dyeing Line A', 'Folding Line 1', 'RO Plant & Utility', 'Boiler Utility'],
        clerical: ['Clerical Work — Office / Accounts', 'Clerical Work — Store / Dispatch', 'Clerical Work — HR / Timekeeper']
      };
    const mOpts = workOpts.machines.map(m => `<option value="${esc(m)}" data-wt="Machine" ${selectedVal === m ? 'selected' : ''}>${esc(m)}</option>`).join('');
    const cOpts = workOpts.clerical.map(c => `<option value="${esc(c)}" data-wt="Clerical Work" ${selectedVal === c ? 'selected' : ''}>${esc(c)}</option>`).join('');
    const allKnown = workOpts.machines.concat(workOpts.clerical);
    const customOpt = selectedVal && !allKnown.includes(selectedVal)
      ? `<option value="${esc(selectedVal)}" data-wt="${selectedVal.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine'}" selected>${esc(selectedVal)}</option>`
      : '';
    return `${customOpt}<optgroup label="Machines">${mOpts}</optgroup><optgroup label="Clerical Work">${cOpts}</optgroup>`;
  }

  function debounce(fn, waitMs) {
    let t = null;
    return function(...args) {
      clearTimeout(t);
      t = setTimeout(() => fn.apply(this, args), waitMs || 120);
    };
  }

  function getMachinesForDept(dept, workTypeVal, includeAll) {
    const allM = (window.AlgoriseAttendance && AlgoriseAttendance.getMachines)
      ? AlgoriseAttendance.getMachines().filter(m => m.status !== 'Inactive')
      : [];
    const targetWt = workTypeVal || 'Machine';
    const byWt = allM.filter(m => (m.workType || 'Machine') === targetWt);
    const baseList = byWt.length ? byWt : allM;
    if (includeAll || !dept || dept === 'ALL') {
      return baseList.map(m => m.name);
    }
    const normD = (window.AlgoriseAttendance && AlgoriseAttendance.normalizeDeptName)
      ? AlgoriseAttendance.normalizeDeptName(dept)
      : String(dept || '').trim().toUpperCase();
    const matched = baseList.filter(m => String(m.dept || '').trim().toUpperCase() === normD).map(m => m.name);
    if (matched.length) {
      const rest = baseList.filter(m => String(m.dept || '').trim().toUpperCase() !== normD).map(m => m.name);
      return { matched, rest };
    }
    return baseList.map(m => m.name);
  }

  function renderCascadedWorkOptions(dept, workTypeVal, selectedVal, includeAll) {
    const res = getMachinesForDept(dept, workTypeVal, includeAll);
    if (Array.isArray(res)) {
      const list = selectedVal && !res.includes(selectedVal) ? [selectedVal].concat(res) : res;
      return list.map(m => `<option value="${esc(m)}" ${m === selectedVal ? 'selected' : ''}>${esc(m)}</option>`).join('');
    }
    const customOpt = selectedVal && !res.matched.includes(selectedVal) && !res.rest.includes(selectedVal)
      ? `<option value="${esc(selectedVal)}" selected>${esc(selectedVal)}</option>` : '';
    const mHtml = res.matched.map(m => `<option value="${esc(m)}" ${m === selectedVal ? 'selected' : ''}>${esc(m)}</option>`).join('');
    const rHtml = res.rest.map(m => `<option value="${esc(m)}" ${m === selectedVal ? 'selected' : ''}>${esc(m)}</option>`).join('');
    return `${customOpt}<optgroup label="Dept Matched (${esc(dept)})">${mHtml}</optgroup>${rHtml ? `<optgroup label="Other Machines">${rHtml}</optgroup>` : ''}`;
  }

  function compressImageToDataUrl(file, cb) {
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

  function bindPhotoUploadInput(fileEl, previewEl, stateObj, removeBtnEl) {
    function renderBox() {
      if (previewEl) {
        previewEl.innerHTML = stateObj.photoDataUrl
          ? `<img src="${stateObj.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="Employee">`
          : '<span class="small text-muted fw-bold" style="font-size:10px;">No Photo</span>';
      }
      if (removeBtnEl) removeBtnEl.style.display = stateObj.photoDataUrl ? 'inline-block' : 'none';
    }
    renderBox();
    if (fileEl) {
      fileEl.onchange = function() {
        const f = this.files && this.files[0];
        if (!f) return;
        compressImageToDataUrl(f, url => {
          stateObj.photoDataUrl = url;
          stateObj.manualCameraPhoto = true;
          renderBox();
          toast('Employee photo captured!', 'success');
        });
      };
    }
    if (removeBtnEl) {
      removeBtnEl.onclick = function() {
        stateObj.photoDataUrl = '';
        stateObj.manualCameraPhoto = false;
        if (fileEl) fileEl.value = '';
        renderBox();
        toast('Photo removed.', 'info');
      };
    }
    return renderBox;
  }

  function filterRosterByQuery(roster, rawQ) {
    const q = String(rawQ || '').trim().toLowerCase();
    if (!q) return roster;
    const normQ = q.replace(/[-\s]+/g, '');
    const exactLast4 = [];
    const partial = [];
    roster.forEach(e => {
      const code = String(e.code || '').toLowerCase();
      const normCode = code.replace(/[-\s]+/g, '');
      const last4 = String(e.aadhaarLast4 || code.slice(-4)).toLowerCase();
      const name = String(e.employee || '').toLowerCase();
      const dept = String(e.dept || '').toLowerCase();
      if (last4 === normQ || normCode.endsWith(normQ)) {
        exactLast4.push(e);
      } else if (code.includes(q) || normCode.includes(normQ) || last4.includes(normQ) || name.includes(q) || dept.includes(q)) {
        partial.push(e);
      }
    });
    return exactLast4.concat(partial);
  }

  function empOptionsHtml(list) {
    const roster = Array.isArray(list) ? list : (window.AlgoriseAttendance ? window.AlgoriseAttendance.getRoster() : []);
    if (!roster.length) return '<option value="" disabled selected>No matching employee found</option>';
    return roster.map(e => {
      const last4 = e.aadhaarLast4 || String(e.code || '').slice(-4);
      return `<option value="${esc(e.code)}">${esc(e.code)} [${esc(last4)}] — ${esc(e.employee)} (${esc(e.dept)})</option>`;
    }).join('');
  }

  function empPickerHtml(selectId, placeholder, withPhotoCard, syncTargets) {
    const ph = placeholder || 'Last 4 digits of Emp ID (e.g. 0767) or Name...';
    const tgtAttrs = syncTargets
      ? `data-dept-target="${esc(syncTargets.dept || '')}" data-desig-target="${esc(syncTargets.desig || '')}" data-wt-target="${esc(syncTargets.wt || '')}" data-machine-target="${esc(syncTargets.machine || '')}" data-shift-target="${esc(syncTargets.shift || '')}"`
      : '';
    const roster = window.AlgoriseAttendance ? window.AlgoriseAttendance.getRoster() : [];
    const firstEmp = roster[0] || null;
    const firstWork = firstEmp && window.AlgoriseAttendance && AlgoriseAttendance.inferWorkAssignment
      ? (firstEmp.machineOrWork || AlgoriseAttendance.inferWorkAssignment(firstEmp).machineOrWork)
      : 'Folding Line 1';
    const firstAvatar = firstEmp && firstEmp.photoDataUrl
      ? `<img src="${firstEmp.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="Photo">`
      : `<span class="fw-bold text-primary" style="font-size:15px;">${esc(((firstEmp && firstEmp.employee) || 'OP').slice(0, 2))}</span>`;
    const cardHtml = withPhotoCard ? `
      <div class="d-flex align-items-center gap-2 p-2 mt-1 rounded border bg-light" data-emp-card-for="${esc(selectId)}">
        <div data-emp-photo-box="${esc(selectId)}" style="width:52px;height:52px;border-radius:10px;background:#e2e8f0;display:flex;align-items:center;justify-content:center;overflow:hidden;border:2px solid #cbd5e1;flex-shrink:0;">
          ${firstAvatar}
        </div>
        <div class="flex-grow-1 min-w-0" style="font-size:11px;line-height:1.35;">
          <div class="fw-bold text-dark text-truncate" data-emp-card-name="${esc(selectId)}">${firstEmp ? esc(firstEmp.employee) : 'No Employee'}</div>
          <div class="text-muted text-truncate" data-emp-card-meta="${esc(selectId)}">${firstEmp ? esc(`${firstEmp.code} • ${firstEmp.dept} • ${firstEmp.designation || 'Operator'} • ${firstWork}`) : ''}</div>
          <div class="d-flex gap-2 align-items-center mt-1 flex-wrap">
            <label class="text-primary fw-semibold d-inline-block mb-0" style="cursor:pointer;font-size:11px;">
              + Change / Add Photo
              <input type="file" accept="image/*" class="d-none" data-emp-card-photo-input="${esc(selectId)}">
            </label>
            <button type="button" class="btn btn-link text-danger p-0 fw-semibold" data-emp-card-remove-photo="${esc(selectId)}" style="font-size:11px;display:${firstEmp && firstEmp.photoDataUrl ? 'inline-block' : 'none'};text-decoration:underline;">
              Remove Photo
            </button>
            <button type="button" class="btn btn-link text-info p-0 fw-semibold" data-emp-card-history="${esc(selectId)}" data-emp-code="${firstEmp ? esc(firstEmp.code) : ''}" style="font-size:11px;text-decoration:underline;">
              View History
            </button>
          </div>
        </div>
      </div>` : '';
    return `
      <div class="input-group input-group-sm mb-1">
        <span class="input-group-text bg-light text-muted">Search</span>
        <input type="text" class="form-control form-control-sm" id="${esc(selectId)}Search" data-emp-search-for="${esc(selectId)}" placeholder="${esc(ph)}" autocomplete="off">
        <button type="button" class="btn btn-outline-secondary" data-emp-clear-for="${esc(selectId)}" title="Reset list">&times;</button>
      </div>
      <select id="${esc(selectId)}" class="form-select form-select-sm" ${tgtAttrs}>${empOptionsHtml()}</select>
      <div class="text-muted mt-1" style="font-size:11px;" data-emp-match-info="${esc(selectId)}"></div>
      ${cardHtml}`;
  }

  function syncEmployeePickerSelection(sel) {
    if (!sel || !window.AlgoriseAttendance) return;
    const targetId = sel.id;
    const roster = window.AlgoriseAttendance.getRoster();
    const emp = roster.find(x => x.code === sel.value) || null;
    const card = document.querySelector(`[data-emp-card-for="${targetId}"]`);
    if (card && emp) {
      const box = card.querySelector(`[data-emp-photo-box="${targetId}"]`);
      const nm = card.querySelector(`[data-emp-card-name="${targetId}"]`);
      const mt = card.querySelector(`[data-emp-card-meta="${targetId}"]`);
      const w = emp.machineOrWork || (AlgoriseAttendance.inferWorkAssignment ? AlgoriseAttendance.inferWorkAssignment(emp).machineOrWork : 'Folding Line 1');
      if (box) {
        box.innerHTML = emp.photoDataUrl
          ? `<img src="${emp.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="Photo">`
          : `<span class="fw-bold text-primary" style="font-size:15px;">${esc((emp.employee || 'OP').slice(0, 2))}</span>`;
      }
      const remBtn = card.querySelector(`[data-emp-card-remove-photo="${targetId}"]`);
      if (remBtn) remBtn.style.display = emp.photoDataUrl ? 'inline-block' : 'none';
      const histBtn = card.querySelector(`[data-emp-card-history="${targetId}"]`);
      if (histBtn) histBtn.setAttribute('data-emp-code', emp.code);
      if (nm) nm.textContent = emp.employee;
      if (mt) mt.textContent = `${emp.code} • ${emp.dept} • ${emp.designation || 'Operator'} • ${w}`;
    }
    if (!emp) return;
    const deptTgt = sel.getAttribute('data-dept-target');
    const desigTgt = sel.getAttribute('data-desig-target');
    const wtTgt = sel.getAttribute('data-wt-target');
    const machTgt = sel.getAttribute('data-machine-target');
    const shiftTgt = sel.getAttribute('data-shift-target');
    if (shiftTgt && emp.shift) {
      const shEl = document.getElementById(shiftTgt);
      if (shEl) {
        const matchOpt = [...shEl.options].find(o => o.value === emp.shift || o.value.toLowerCase().includes(String(emp.shift).split('(')[0].trim().toLowerCase()));
        if (matchOpt) shEl.value = matchOpt.value;
      }
    }
    if (deptTgt) {
      const dEl = document.getElementById(deptTgt);
      if (dEl && emp.dept) dEl.value = emp.dept;
    }
    if (desigTgt) {
      const dgEl = document.getElementById(desigTgt);
      if (dgEl && emp.designation) {
        if (![...dgEl.options].some(o => o.value === emp.designation)) {
          const opt = document.createElement('option');
          opt.value = emp.designation;
          opt.textContent = emp.designation;
          dgEl.insertBefore(opt, dgEl.firstChild);
        }
        dgEl.value = emp.designation;
      }
    }
    const assigned = emp.machineOrWork || (AlgoriseAttendance.inferWorkAssignment ? AlgoriseAttendance.inferWorkAssignment(emp).machineOrWork : '');
    const assignedWt = emp.workType || (assigned.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
    if (wtTgt) {
      const wtEl = document.getElementById(wtTgt);
      if (wtEl) {
        wtEl.value = assignedWt;
        if (typeof wtEl.onchange === 'function') wtEl.onchange();
      }
    }
    if (machTgt && assigned) {
      const mEl = document.getElementById(machTgt);
      if (mEl) {
        if (![...mEl.options].some(o => o.value === assigned)) {
          const opt = document.createElement('option');
          opt.value = assigned;
          opt.textContent = assigned;
          mEl.insertBefore(opt, mEl.firstChild);
        }
        mEl.value = assigned;
      }
    }
  }

  function bindGlobalEmployeePickerEvents() {
    if (typeof document === 'undefined' || document._algEmpPickerBound) return;
    document._algEmpPickerBound = true;
    function applyFilter(inputEl) {
      const targetId = inputEl.getAttribute('data-emp-search-for');
      const sel = document.getElementById(targetId);
      if (!sel || !window.AlgoriseAttendance) return;
      const roster = window.AlgoriseAttendance.getRoster();
      const q = inputEl.value || '';
      const matches = filterRosterByQuery(roster, q);
      sel.innerHTML = empOptionsHtml(matches);
      if (matches.length) sel.value = matches[0].code;
      syncEmployeePickerSelection(sel);
      const info = document.querySelector(`[data-emp-match-info="${targetId}"]`);
      if (info) {
        if (!q.trim()) {
          info.textContent = '';
          info.className = 'text-muted mt-1';
        } else if (matches.length) {
          const top = matches[0];
          const l4 = top.aadhaarLast4 || String(top.code || '').slice(-4);
          info.textContent = `Selected: ${top.employee} (${top.code}, Last 4: ${l4}) • ${matches.length} of ${roster.length} match(es)`;
          info.className = 'text-success fw-semibold mt-1';
        } else {
          info.textContent = `No employee found matching "${q.trim()}"`;
          info.className = 'text-danger fw-semibold mt-1';
        }
      }
    }
    document.addEventListener('input', e => {
      if (e.target && e.target.hasAttribute && e.target.hasAttribute('data-emp-search-for')) {
        applyFilter(e.target);
      }
    });
    document.addEventListener('change', e => {
      if (e.target && e.target.tagName === 'SELECT' && document.querySelector(`[data-emp-card-for="${e.target.id}"]`)) {
        syncEmployeePickerSelection(e.target);
      }
      if (e.target && e.target.hasAttribute && e.target.hasAttribute('data-emp-card-photo-input')) {
        const targetId = e.target.getAttribute('data-emp-card-photo-input');
        const sel = document.getElementById(targetId);
        const f = e.target.files && e.target.files[0];
        if (!sel || !sel.value || !f || !window.AlgoriseAttendance) return;
        compressImageToDataUrl(f, url => {
          if (AlgoriseAttendance.updateEmployeeAssignment) {
            AlgoriseAttendance.updateEmployeeAssignment(sel.value, { photoDataUrl: url });
          }
          syncEmployeePickerSelection(sel);
          toast('Updated employee photo cleanly!', 'success');
        });
      }
    });
    document.addEventListener('click', e => {
      const remPhotoBtn = e.target && e.target.closest ? e.target.closest('[data-emp-card-remove-photo]') : null;
      if (remPhotoBtn) {
        const targetId = remPhotoBtn.getAttribute('data-emp-card-remove-photo');
        const sel = document.getElementById(targetId);
        if (sel && sel.value && window.AlgoriseAttendance && AlgoriseAttendance.updateEmployeeAssignment) {
          AlgoriseAttendance.updateEmployeeAssignment(sel.value, { photoDataUrl: '' });
          syncEmployeePickerSelection(sel);
          toast('Removed employee photo.', 'info');
        }
        return;
      }
      const clearBtn = e.target && e.target.closest ? e.target.closest('[data-emp-clear-for]') : null;
      if (!clearBtn) return;
      const targetId = clearBtn.getAttribute('data-emp-clear-for');
      const inp = document.querySelector(`[data-emp-search-for="${targetId}"]`);
      if (inp) {
        inp.value = '';
        applyFilter(inp);
        inp.focus();
      }
    });
  }

  function kpiRowHtml(cards) {
    return `<div class="row g-3 mb-4">${cards.map(c => `
      <div class="col-6 col-md-3">
        <div class="card border-0 shadow-sm h-100" style="border-radius:12px;">
          <div class="card-body py-3 px-3">
            <div class="text-muted small fw-semibold text-uppercase" style="font-size:11px;">${esc(c.label)}</div>
            <div class="fs-4 fw-bold mt-1" style="color:${c.color || '#0f172a'};">${esc(c.value)}</div>
            ${c.sub ? `<div class="text-muted" style="font-size:11px;">${esc(c.sub)}</div>` : ''}
          </div>
        </div>
      </div>`).join('')}</div>`;
  }

  function isSupervisorSession() {
    const sess = (typeof window !== 'undefined' && window.AlgoriseRBAC && typeof window.AlgoriseRBAC.getSession === 'function')
      ? window.AlgoriseRBAC.getSession()
      : null;
    return !!(sess && sess.user && sess.user.roleKey === 'supervisor');
  }

  function empPhotoAvatarHtml(emp, size) {
    const px = Number(size || 40);
    const name = (emp && emp.employee) || 'OP';
    const initials = name.split(/\s+/).slice(0, 2).map(w => w[0] || '').join('') || 'OP';
    const inner = (emp && emp.photoDataUrl)
      ? `<img src="${emp.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="Photo">`
      : `<span style="font-weight:800;font-size:${Math.max(10, Math.round(px * 0.34))}px;color:#475569;">${esc(initials)}</span>`;
    return `<div style="width:${px}px;height:${px}px;min-width:${px}px;border-radius:10px;background:#e2e8f0;border:1px solid #cbd5e1;display:flex;align-items:center;justify-content:center;overflow:hidden;flex-shrink:0;" title="${emp && emp.photoDataUrl ? 'Employee Photo' : 'No Photo Uploaded Yet'}">${inner}</div>`;
  }

  function openQuickMasterModal(initialKind) {
    if (typeof document === 'undefined' || !window.AlgoriseAttendance) return;
    let kind = initialKind || 'department';
    let editId = '';
    const KINDS = [
      { key: 'department', label: 'Departments', singular: 'Department' },
      { key: 'machine', label: 'Machines & Clerical', singular: 'Machine / Work' },
      { key: 'designation', label: 'Designations / Posts', singular: 'Designation' }
    ];
    let modal = document.getElementById('algQuickMasterModal');
    if (!modal) {
      modal = document.createElement('div');
      modal.className = 'modal fade';
      modal.id = 'algQuickMasterModal';
      modal.tabIndex = -1;
      modal.style.zIndex = '1075';
      modal.innerHTML = '<div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content" id="algQuickMasterContent"></div></div>';
      document.body.appendChild(modal);
    }

    function refreshAllOpenSelects() {
      const workOpts = AlgoriseAttendance.getWorkOptions ? AlgoriseAttendance.getWorkOptions() : { machines: [], clerical: [], designations: [], departments: [] };
      const depts = workOpts.departments || [];
      ['attManDeptSel', 'inlineManDeptSel', 'manDeptSel', 'supManDeptSel', 'attDeptSel', 'supDept', 'ecDept', 'aoDept'].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        const cur = el.value;
        const hasAll = id === 'attDeptSel';
        el.innerHTML = (hasAll ? '<option value="ALL">All Departments</option>' : '') + depts.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('');
        if ([...el.options].some(o => o.value === cur)) el.value = cur;
      });
      ['attManDesigSel', 'inlineManDesigSel', 'manDesigSel', 'supManDesigSel', 'supDesig', 'ecDesig', 'aoDesig'].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        const cur = el.value;
        el.innerHTML = designationOptionsHtml(cur);
      });
      ['attManWorkItemSel', 'inlineManWorkItem', 'manWorkItemSel', 'supManMachSel', 'attAddWorkItem'].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        const cur = el.value;
        el.innerHTML = workSelectOptionsHtml(cur);
      });
    }

    function renderQuick() {
      const spec = KINDS.find(k => k.key === kind) || KINDS[0];
      const items = AlgoriseAttendance.getMasterList(spec.key);
      const depts = AlgoriseAttendance.getDepartments ? AlgoriseAttendance.getDepartments().map(d => d.name) : [];
      const editingItem = editId ? items.find(x => x.id === editId) : null;
      const box = modal.querySelector('#algQuickMasterContent');
      if (!box) return;
      box.innerHTML = `
        <div class="modal-header py-2.5 bg-light">
          <div>
            <h5 class="modal-title fw-bold mb-0">Manage Departments, Machines &amp; Designations</h5>
            <div class="text-muted" style="font-size:11px;">Add, Edit, or Delete &bull; Updates Attendance Dropdowns &amp; Auto-Syncs Across All Devices</div>
          </div>
          <button type="button" class="btn-close" data-bs-dismiss="modal" onclick="AlgorisePages.closeModal('algQuickMasterModal')"></button>
        </div>
        <div class="modal-body p-3">
          <div class="d-flex flex-wrap gap-2 mb-3">
            ${KINDS.map(k => `
              <button type="button" class="btn btn-sm ${k.key === spec.key ? 'btn-primary fw-bold' : 'btn-outline-secondary'} qm-tab-btn" data-qm-kind="${k.key}">
                ${esc(k.label)} (${AlgoriseAttendance.getMasterList(k.key).length})
              </button>
            `).join('')}
          </div>
          <div class="p-3 rounded border ${editingItem ? 'border-warning bg-warning bg-opacity-10' : 'bg-light'} mb-3">
            <div class="d-flex justify-content-between align-items-center mb-2">
              <strong class="small">${editingItem ? `Edit ${esc(spec.singular)}: ${esc(editingItem.name)}` : `+ Add New ${esc(spec.singular)}`}</strong>
              ${editingItem ? '<button type="button" id="qmCancelEdit" class="btn btn-xs btn-link text-secondary p-0">Cancel Edit</button>' : ''}
            </div>
            <div class="row g-2 align-items-end">
              <div class="col-md-4">
                <label class="form-label small fw-semibold mb-1">${esc(spec.singular)} Name *</label>
                <input id="qmNameIn" class="form-control form-control-sm" value="${esc((editingItem && editingItem.name) || '')}" placeholder="Enter ${esc(spec.singular.toLowerCase())} name">
              </div>
              ${spec.key === 'machine' ? `
                <div class="col-md-3">
                  <label class="form-label small fw-semibold mb-1">Work Type</label>
                  <select id="qmWtIn" class="form-select form-select-sm">
                    <option value="Machine" ${editingItem && editingItem.workType === 'Clerical Work' ? '' : 'selected'}>Machine</option>
                    <option value="Clerical Work" ${editingItem && editingItem.workType === 'Clerical Work' ? 'selected' : ''}>Clerical Work</option>
                  </select>
                </div>
                <div class="col-md-3">
                  <label class="form-label small fw-semibold mb-1">Department</label>
                  <select id="qmDeptIn" class="form-select form-select-sm">${depts.map(d => `<option value="${esc(d)}" ${editingItem && editingItem.dept === d ? 'selected' : ''}>${esc(d)}</option>`).join('')}</select>
                </div>
              ` : spec.key === 'department' ? `
                <div class="col-md-6">
                  <label class="form-label small fw-semibold mb-1">Department Head (Optional)</label>
                  <input id="qmExtraIn" class="form-control form-control-sm" value="${esc((editingItem && editingItem.head) || '')}" placeholder="Head / Supervisor name">
                </div>
              ` : `
                <div class="col-md-6">
                  <label class="form-label small fw-semibold mb-1">Department Scope</label>
                  <input id="qmExtraIn" class="form-control form-control-sm" value="${esc((editingItem && editingItem.dept) || 'ALL')}" placeholder="ALL or Department">
                </div>
              `}
              <div class="col-md-2">
                <button type="button" id="qmSaveBtn" class="btn btn-sm ${editingItem ? 'btn-warning' : 'btn-primary'} fw-bold w-100">${editingItem ? 'Update' : 'Add'}</button>
              </div>
            </div>
          </div>
          <div class="table-responsive" style="max-height:300px;overflow:auto;">
            <table class="table table-sm table-hover align-middle mb-0" style="font-size:12.5px;">
              <thead class="table-light">
                <tr><th>Name</th><th>Details</th><th>Status</th><th class="text-end">Action</th></tr>
              </thead>
              <tbody>
                ${items.map(item => `
                  <tr data-qm-id="${esc(item.id)}">
                    <td class="fw-bold">${esc(item.name)}</td>
                    <td class="text-muted small">${esc(item.workType || item.head || item.dept || '-')}</td>
                    <td><span class="badge ${item.status === 'Inactive' ? 'bg-secondary' : 'bg-success'}">${esc(item.status || 'Active')}</span></td>
                    <td class="text-end text-nowrap">
                      <button type="button" class="btn btn-xs btn-outline-primary qm-edit-btn me-1">Edit</button>
                      <button type="button" class="btn btn-xs btn-outline-danger qm-del-btn">Delete</button>
                    </td>
                  </tr>
                `).join('') || '<tr><td colspan="4" class="text-center text-muted py-3">No items yet.</td></tr>'}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal-footer py-2 justify-content-between">
          <a href="${spec.key === 'department' ? 'departments.html' : spec.key === 'machine' ? 'machines.html' : 'posts.html'}" class="btn btn-sm btn-outline-secondary">Open Full ${esc(spec.label)} Page &rarr;</a>
          <button type="button" class="btn btn-sm btn-secondary" data-bs-dismiss="modal" onclick="AlgorisePages.closeModal('algQuickMasterModal')">Done</button>
        </div>`;

      box.querySelectorAll('.qm-tab-btn').forEach(b => {
        b.onclick = () => { kind = b.dataset.qmKind; editId = ''; renderQuick(); };
      });
      const cancelEditBtn = box.querySelector('#qmCancelEdit');
      if (cancelEditBtn) cancelEditBtn.onclick = () => { editId = ''; renderQuick(); };
      box.querySelectorAll('.qm-edit-btn').forEach(b => {
        b.onclick = () => { editId = b.closest('tr').dataset.qmId; renderQuick(); };
      });
      box.querySelectorAll('.qm-del-btn').forEach(b => {
        b.onclick = () => {
          const id = b.closest('tr').dataset.qmId;
          const it = items.find(x => x.id === id);
          if (!confirm(`Delete "${it ? it.name : id}"?`)) return;
          AlgoriseAttendance.deleteMasterItem(spec.key, id);
          if (editId === id) editId = '';
          toast(`Deleted "${it ? it.name : id}"`, 'info');
          refreshAllOpenSelects();
          renderQuick();
        };
      });
      box.querySelector('#qmSaveBtn').onclick = () => {
        const nameVal = (box.querySelector('#qmNameIn').value || '').trim();
        const payload = { id: editId || undefined, name: nameVal, status: 'Active' };
        if (spec.key === 'machine') {
          payload.workType = box.querySelector('#qmWtIn').value || 'Machine';
          payload.dept = box.querySelector('#qmDeptIn').value || 'FOLDING';
        } else if (spec.key === 'department') {
          payload.head = (box.querySelector('#qmExtraIn').value || '').trim() || 'Section Incharge';
          payload.branch = 'JMFU2 (Tantithaiya)';
        } else {
          payload.dept = (box.querySelector('#qmExtraIn').value || '').trim() || 'ALL';
        }
        const res = AlgoriseAttendance.upsertMasterItem(spec.key, payload);
        if (res && res.error) { toast(res.message, 'danger'); return; }
        editId = '';
        toast(`Saved ${res.name} (synced)!`, 'success');
        refreshAllOpenSelects();
        renderQuick();
      };
    }

    renderQuick();
    openModal('algQuickMasterModal');
  }

  function breadcrumbHtml(title) {
    const isSup = isSupervisorSession();
    return `<div class="d-flex flex-wrap justify-content-between align-items-center mb-3 gap-2">
      <div>
        <h4 class="fw-bold mb-0">${esc(title)}</h4>
        <div class="text-muted small">Process House HRMS &bull; Unit JMFU2 (17-33-37, Tantithaiya, Surat)</div>
      </div>
      <div class="d-flex flex-wrap gap-1 align-items-center">
        <a href="attendance.html" class="btn btn-sm btn-outline-primary">Daily Muster</a>
        <a href="departments.html" class="btn btn-sm btn-outline-secondary">Departments</a>
        <a href="machines.html" class="btn btn-sm btn-outline-secondary">Machines</a>
        <a href="posts.html" class="btn btn-sm btn-outline-secondary">Designations</a>
        <button type="button" class="btn btn-sm btn-outline-dark fw-semibold" data-open-quick-master="department">+ Dept / Machine / Desig</button>
        ${isSup
          ? '<a href="supervisor.html" class="btn btn-sm btn-outline-success">Supervisor Phone Onboard</a>'
          : '<a href="payroll.html" class="btn btn-sm btn-outline-success">Payroll Console</a>'}
      </div>
    </div>`;
  }

  function punchedNameListCardHtml(punches, rosterMap, dateLabel, shiftLabel) {
    const list = punches || [];
    const subtitle = [dateLabel || 'All Dates', shiftLabel && shiftLabel !== 'ALL' ? shiftLabel : 'All Shifts'].join(' • ');
    return `
      <div class="card border-0 shadow-sm mt-3 mb-3" style="border-radius:12px;border-left:4px solid #0f766e !important;">
        <div class="card-body p-3">
          <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-2">
            <div>
              <h6 class="fw-bold mb-0">Punched Employees — Name List View</h6>
              <div class="text-muted small">${esc(subtitle)} &bull; Click Employee ID or History for full attendance trail</div>
            </div>
            <span class="badge bg-success">${list.length} Punched</span>
          </div>
          ${list.length ? `
          <div class="row g-2">
            ${list.map((p, idx) => {
              const rEmp = (rosterMap && rosterMap[p.code]) || p;
              const l4 = (rEmp && rEmp.aadhaarLast4) || String(p.code || '').slice(-4);
              const dHrs = Number(p.dutyHours !== undefined ? p.dutyHours : 12);
              return `
              <div class="col-12 col-md-6 col-xl-4">
                <div class="p-2 rounded border bg-light d-flex align-items-center justify-content-between gap-2 h-100">
                  <div class="d-flex align-items-center gap-2 min-w-0">
                    <span class="badge bg-secondary">${idx + 1}</span>
                    <a href="javascript:void(0)" data-emp-code="${esc(p.code)}" class="text-decoration-none">${empPhotoAvatarHtml(rEmp, 38)}</a>
                    <div class="min-w-0" style="font-size:12px;line-height:1.3;">
                      <div class="fw-bold text-dark text-truncate">${esc(p.employee)}</div>
                      <div class="text-muted text-truncate" style="font-size:11px;">
                        <a href="javascript:void(0)" data-emp-code="${esc(p.code)}" class="fw-bold text-primary text-decoration-none">${esc(p.code)} [${esc(l4)}]</a>
                        &bull; ${esc(p.dept || '')}
                      </div>
                      <div class="text-muted text-truncate" style="font-size:10.5px;">
                        ${esc(p.date || '')} &bull; ${esc(p.shift || 'Day Shift A')} &bull; ${esc(p.machineOrWork || '-')} &bull; <strong>${dHrs}h</strong>
                      </div>
                    </div>
                  </div>
                  <div class="d-flex flex-column gap-1 flex-shrink-0">
                    <button type="button" class="btn btn-xs btn-outline-info py-0 px-1" style="font-size:10px;" data-emp-code="${esc(p.code)}">History</button>
                    <button type="button" class="btn btn-xs btn-outline-primary py-0 px-1 alg-edit-punch-btn" style="font-size:10px;" data-punch-id="${esc(p.id)}">Edit</button>
                    <button type="button" class="btn btn-xs btn-outline-danger py-0 px-1 alg-del-punch-btn" style="font-size:10px;" data-punch-id="${esc(p.id)}">Delete</button>
                  </div>
                </div>
              </div>`;
            }).join('')}
          </div>` : `<div class="text-muted small py-2">No punches recorded yet for this date / shift filter.</div>`}
        </div>
      </div>`;
  }

  function openEditPunchModal(punchId, onSaved) {
    const punches = AlgoriseAttendance.getPunches();
    const p = punches.find(x => x.id === punchId);
    if (!p) { toast('Punch record not found.', 'warning'); return; }
    let modal = document.getElementById('algGlobalEditPunchModal');
    if (!modal) {
      modal = document.createElement('div');
      modal.className = 'modal fade';
      modal.id = 'algGlobalEditPunchModal';
      modal.tabIndex = -1;
      modal.style.zIndex = '1075';
      document.body.appendChild(modal);
    }
    const workOpts = AlgoriseAttendance.getWorkOptions ? AlgoriseAttendance.getWorkOptions() : {
      machines: ['Jet Dyeing #1', 'Folding Line 1'], clerical: ['Clerical Work — Office / Accounts']
    };
    const isClerical = p.workType === 'Clerical Work';
    const workList = isClerical ? workOpts.clerical : workOpts.machines;
    const allWork = workList.includes(p.machineOrWork) ? workList : [p.machineOrWork].concat(workList).filter(Boolean);
    modal.innerHTML = `
      <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title fw-bold">Edit Punch &bull; ${esc(p.id)} (${esc(p.employee)})</h5>
          <button type="button" class="btn-close" onclick="AlgorisePages.closeModal('algGlobalEditPunchModal')"></button>
        </div>
        <div class="modal-body">
          <div class="row g-2 mb-2">
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Date</label>
              <input type="date" id="epDateIn" class="form-control form-control-sm" value="${esc(p.date || new Date().toISOString().slice(0, 10))}">
            </div>
            <div class="col-md-8">
              <label class="form-label small fw-semibold">Shift</label>
              <select id="epShiftSel" class="form-select form-select-sm">${shiftOptionsHtml(p.shift, false)}</select>
            </div>
          </div>
          <div class="row g-2 mb-2">
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Department</label>
              <select id="epDeptSel" class="form-select form-select-sm">${deptOptionsHtml(false)}</select>
            </div>
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Machine / Clerical Work</label>
              <select id="epWorkItemSel" class="form-select form-select-sm">
                ${allWork.map(m => `<option value="${esc(m)}" ${m === p.machineOrWork ? 'selected' : ''}>${esc(m)}</option>`).join('')}
              </select>
            </div>
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Designation / Post</label>
              <select id="epDesigSel" class="form-select form-select-sm">${designationOptionsHtml(p.designation || 'Machine Operator')}</select>
            </div>
          </div>
          <div class="row g-2">
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Work Type</label>
              <select id="epWorkTypeSel" class="form-select form-select-sm">
                <option value="Machine" ${!isClerical ? 'selected' : ''}>Machine</option>
                <option value="Clerical Work" ${isClerical ? 'selected' : ''}>Clerical Work</option>
              </select>
            </div>
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Hours of Duty</label>
              <input type="number" step="0.5" min="0.5" max="24" id="epHoursIn" class="form-control form-control-sm" value="${Number(p.dutyHours !== undefined ? p.dutyHours : 12)}">
            </div>
            <div class="col-md-4">
              <label class="form-label small fw-semibold">Punch Type</label>
              <select id="epTypeSel" class="form-select form-select-sm">
                <option value="CHECK_IN" ${p.type !== 'CHECK_OUT' ? 'selected' : ''}>CHECK_IN</option>
                <option value="CHECK_OUT" ${p.type === 'CHECK_OUT' ? 'selected' : ''}>CHECK_OUT</option>
              </select>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('algGlobalEditPunchModal')">Cancel</button>
          <button type="button" id="btnSaveEditedPunch" class="btn btn-sm btn-primary fw-bold">Save Punch Changes</button>
        </div>
      </div></div>`;
    const epDept = modal.querySelector('#epDeptSel');
    if (epDept && p.dept) epDept.value = p.dept;
    const epWt = modal.querySelector('#epWorkTypeSel');
    const epWi = modal.querySelector('#epWorkItemSel');
    if (epWt && epWi) {
      epWt.onchange = () => {
        const list = epWt.value === 'Clerical Work' ? workOpts.clerical : workOpts.machines;
        epWi.innerHTML = list.map(item => `<option value="${esc(item)}">${esc(item)}</option>`).join('');
      };
    }
    modal.querySelector('#btnSaveEditedPunch').onclick = () => {
      const updated = AlgoriseAttendance.updatePunch(punchId, {
        date: modal.querySelector('#epDateIn').value,
        shift: modal.querySelector('#epShiftSel').value,
        dept: modal.querySelector('#epDeptSel').value,
        designation: modal.querySelector('#epDesigSel').value,
        workType: modal.querySelector('#epWorkTypeSel').value,
        machineOrWork: modal.querySelector('#epWorkItemSel').value,
        dutyHours: Number(modal.querySelector('#epHoursIn').value || 12),
        type: modal.querySelector('#epTypeSel').value
      });
      closeModal('algGlobalEditPunchModal');
      if (updated) toast(`Updated punch ${updated.id} for ${updated.employee} (${updated.date})`, 'success');
      if (typeof onSaved === 'function') onSaved();
    };
    openModal('algGlobalEditPunchModal');
  }

  function bindPunchListActions(container, onChanged) {
    container.querySelectorAll('.alg-edit-punch-btn').forEach(btn => {
      btn.onclick = () => openEditPunchModal(btn.dataset.punchId, onChanged);
    });
    container.querySelectorAll('.alg-del-punch-btn').forEach(btn => {
      btn.onclick = () => {
        const id = btn.dataset.punchId;
        if (!id) return;
        if (typeof window !== 'undefined' && typeof window.confirm === 'function' && !window.confirm(`Delete punch ${id}?`)) return;
        const res = AlgoriseAttendance.deletePunch(id);
        if (res && res.deleted) {
          toast(`Deleted punch ${id} (${res.removed.employee})`, 'info');
          if (typeof onChanged === 'function') onChanged();
        }
      };
    });
  }

  // 1. attendance.html - Daily Muster & Manual Punching (Machine / Clerical Work & Duty Hours)
  function mountAttendancePage(root) {
    let selectedDate = new Date().toISOString().slice(0, 10);
    let deptFilter = 'ALL';
    let searchQ = '';
    function getLiveWorkOpts() {
      return AlgoriseAttendance.getWorkOptions ? AlgoriseAttendance.getWorkOptions() : {
        machines: ['Jet Dyeing #1', 'Jet Dyeing #2', 'RBC Dyeing Line A', 'Folding Line 1', 'RO Plant & Utility', 'Boiler Utility'],
        clerical: ['Clerical Work — Office / Accounts', 'Clerical Work — Store / Dispatch', 'Clerical Work — HR / Timekeeper']
      };
    }

    function workSelectHtml(selectedVal) {
      const workOpts = getLiveWorkOpts();
      const mOpts = workOpts.machines.map(m => `<option value="${esc(m)}" data-wt="Machine" ${selectedVal === m ? 'selected' : ''}>${esc(m)}</option>`).join('');
      const cOpts = workOpts.clerical.map(c => `<option value="${esc(c)}" data-wt="Clerical Work" ${selectedVal === c ? 'selected' : ''}>${esc(c)}</option>`).join('');
      const allKnown = workOpts.machines.concat(workOpts.clerical);
      const customOpt = selectedVal && !allKnown.includes(selectedVal)
        ? `<option value="${esc(selectedVal)}" data-wt="${selectedVal.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine'}" selected>${esc(selectedVal)}</option>`
        : '';
      return `${customOpt}<optgroup label="Machines">${mOpts}</optgroup><optgroup label="Clerical Work">${cOpts}</optgroup>`;
    }

    function musterRowsHtml(filtered, rosterMap) {
      return filtered.map(r => {
        const assignedWork = r.machineOrWork || (AlgoriseAttendance.inferWorkAssignment ? AlgoriseAttendance.inferWorkAssignment(r).machineOrWork : 'Folding Line 1');
        const dHrs = Number(r.dutyHours !== undefined ? r.dutyHours : (r.workedHours || 0));
        const rEmp = rosterMap[r.code] || r;
        return `
        <tr class="alg-lazy-row" data-code="${esc(r.code)}">
          <td><span class="algorise-emp-code-pill" data-emp-code="${esc(r.code)}">${esc(r.code)}</span></td>
          <td>
            <div class="d-flex align-items-center gap-2">
              <a href="javascript:void(0)" data-emp-code="${esc(r.code)}" class="text-decoration-none">${empPhotoAvatarHtml(rEmp, 40)}</a>
              <div>
                <div class="fw-semibold">${esc(r.employee)}</div>
                <div class="text-muted small">${esc(r.designation)}</div>
              </div>
            </div>
          </td>
          <td><div class="small fw-semibold">${esc(r.dept)}</div></td>
          <td>
            <select class="form-select form-select-sm att-work" style="min-width:195px;">
              ${workSelectHtml(assignedWork)}
            </select>
          </td>
          <td>
            <div class="input-group input-group-sm" style="width:105px;">
              <input type="number" step="0.5" min="0" max="24" class="form-control form-control-sm att-duty-hours" value="${dHrs}">
              <span class="input-group-text">h</span>
            </div>
          </td>
          <td><input type="time" class="form-control form-control-sm att-in" style="width:105px;" value="${r.inTime && r.inTime !== '-' ? esc(r.inTime) : ''}"></td>
          <td><input type="time" class="form-control form-control-sm att-out" style="width:105px;" value="${r.outTime && r.outTime !== '-' ? esc(r.outTime) : ''}"></td>
          <td class="small fw-semibold tabular-nums">${dHrs.toFixed(1)}h <span class="text-success">(+${Number(r.otHours || 0).toFixed(1)}h OT)</span></td>
          <td>
            <select class="form-select form-select-sm att-status" style="width:115px;">
              ${['Present', 'Half Day', 'Absent', 'Week Off', 'On Leave'].map(st => `<option value="${st}" ${r.status === st ? 'selected' : ''}>${st}</option>`).join('')}
            </select>
          </td>
          <td class="small text-muted">${esc(r.source)}</td>
          <td><button type="button" class="btn btn-xs btn-sm btn-primary att-save-btn">Save</button></td>
        </tr>`;
      }).join('') || '<tr><td colspan="11" class="text-center text-muted py-4">No matching employees found.</td></tr>';
    }

    function bindRowSaves(rowsRef) {
      root.querySelectorAll('.att-save-btn').forEach(btn => {
        btn.onclick = () => {
          const tr = btn.closest('tr');
          const code = tr.dataset.code;
          const workSel = tr.querySelector('.att-work');
          const selOpt = workSel.options[workSel.selectedIndex];
          const workType = (selOpt && selOpt.dataset.wt) || (workSel.value.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
          const machineOrWork = workSel.value;
          const dutyHours = Number(tr.querySelector('.att-duty-hours').value || 0);
          const inTime = tr.querySelector('.att-in').value || '-';
          const outTime = tr.querySelector('.att-out').value || '-';
          const status = tr.querySelector('.att-status').value;
          AlgoriseAttendance.markMuster(code, { workType, machineOrWork, dutyHours, inTime, outTime, status, source: 'Manual Muster Edit' }, selectedDate);
          toast(`Saved ${code}: ${machineOrWork} (${dutyHours}h duty, ${status})`, 'success');
          render();
        };
      });
    }

    function render() {
      if (typeof window !== 'undefined') window._algPageRerender = render;
      const workOpts = getLiveWorkOpts();
      const rosterMap = {};
      (AlgoriseAttendance.getRoster ? AlgoriseAttendance.getRoster() : []).forEach(e => { rosterMap[e.code] = e; });
      const rows = AlgoriseAttendance.getDailyMuster(selectedDate);
      const getFiltered = () => rows.filter(r =>
        (deptFilter === 'ALL' || r.dept === deptFilter) &&
        (!searchQ || r.employee.toLowerCase().includes(searchQ) || r.code.toLowerCase().includes(searchQ) || r.dept.toLowerCase().includes(searchQ) || (r.machineOrWork || '').toLowerCase().includes(searchQ))
      );
      const filtered = getFiltered();
      const presentCnt = rows.filter(r => r.status === 'Present').length;
      const absentCnt = rows.filter(r => r.status === 'Absent').length;
      const halfCnt = rows.filter(r => r.status === 'Half Day').length;
      const totalDutyHrs = rows.reduce((s, r) => s + Number(r.dutyHours !== undefined ? r.dutyHours : (r.workedHours || 0)), 0);
      const totalOt = rows.reduce((s, r) => s + Number(r.otHours || 0), 0);

      root.innerHTML = `
        ${breadcrumbHtml('Daily Attendance & Manual Punching (Machine / Clerical Work & Duty Hours)')}
        ${kpiRowHtml([
          { label: 'Present Operators', value: `${presentCnt} / ${rows.length}`, color: '#15803d', sub: 'Synced with Gate & Work Desk' },
          { label: 'Half Day / Short Duty', value: halfCnt, color: '#d97706', sub: 'Below 8.0h Duty Hours' },
          { label: 'Absent / Unmarked', value: absentCnt, color: '#dc2626', sub: 'Flagged for Supervisor Review' },
          { label: 'Total Duty / 2x OT', value: `${totalDutyHrs.toFixed(0)}h (${totalOt.toFixed(1)}h OT)`, color: '#0f766e', sub: 'Machine & Clerical Duty Logged' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body">
            <div class="row g-2 align-items-end">
              <div class="col-md-2">
                <label class="form-label small fw-semibold mb-1">Muster Date</label>
                <input type="date" id="attDateIn" class="form-control form-control-sm" value="${esc(selectedDate)}">
              </div>
              <div class="col-md-2">
                <label class="form-label small fw-semibold mb-1">Department</label>
                <select id="attDeptSel" class="form-select form-select-sm">${deptOptionsHtml(true)}</select>
              </div>
              <div class="col-md-3">
                <label class="form-label small fw-semibold mb-1">Search Employee / Machine</label>
                <input type="text" id="attSearchIn" class="form-control form-control-sm" placeholder="Name, Aadhaar ID, Machine..." value="${esc(searchQ)}">
              </div>
              <div class="col-md-5 d-flex gap-2 flex-wrap justify-content-md-end">
                <button type="button" id="btnOpenAttAddEmp" class="btn btn-sm btn-info text-white fw-semibold">+ Add Employee</button>
                <button type="button" id="btnOpenAttManualPunch" class="btn btn-sm btn-primary">+ Manual Punching</button>
                <a href="attendance-logs.html" class="btn btn-sm btn-outline-dark">Final Manual Punching Page &rarr;</a>
                <button type="button" id="btnBulkPresent" class="btn btn-sm btn-success">Bulk Present</button>
                <button type="button" id="btnExportMuster" class="btn btn-sm btn-outline-primary">Export CSV</button>
              </div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive alg-sticky-table" tabindex="0" role="region" aria-label="Daily Muster Table">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr>
                  <th scope="col">Employee Code</th><th scope="col">Photo &amp; Employee Name</th><th scope="col">Department</th><th scope="col">Machine Working On / Clerical Work</th>
                  <th scope="col">Hours of Duty</th><th scope="col">Check-In</th><th scope="col">Check-Out</th><th scope="col">Duty / OT</th>
                  <th scope="col">Status</th><th scope="col">Source</th><th scope="col">Action</th>
                </tr>
              </thead>
              <tbody id="attMusterTbody">
                ${musterRowsHtml(filtered, rosterMap)}
              </tbody>
            </table>
          </div>
        </div>
        ${punchedNameListCardHtml(
          AlgoriseAttendance.getPunches().filter(p => (p.date || selectedDate) === selectedDate && (deptFilter === 'ALL' || p.dept === deptFilter)),
          rosterMap,
          selectedDate,
          'ALL'
        )}
        <div class="modal fade" id="attManualPunchModal" tabindex="-1" style="z-index:1060;">
          <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
            <div class="modal-header">
              <h5 class="modal-title fw-bold">Manual Punching (Date, Shift, Photo, Dept, Machine, Designation &amp; Hours)</h5>
              <button type="button" class="btn-close" data-bs-dismiss="modal" onclick="AlgorisePages.closeModal('attManualPunchModal')"></button>
            </div>
            <div class="modal-body">
              <div class="row g-2 mb-2">
                <div class="col-md-4">
                  <label class="form-label small fw-semibold">Punch Date</label>
                  <input type="date" id="attManDateIn" class="form-control form-control-sm" value="${esc(selectedDate)}">
                </div>
                <div class="col-md-8">
                  <label class="form-label small fw-semibold">Shift</label>
                  <select id="attManShiftSel" class="form-select form-select-sm">${shiftOptionsHtml('Day Shift A (General Production)', false)}</select>
                </div>
              </div>
              <div class="mb-2">
                <label class="form-label small fw-semibold">Employee (Search by Code / Last 4 Digits or Name)</label>
                ${empPickerHtml('attManEmpSel', null, true, { dept: 'attManDeptSel', desig: 'attManDesigSel', wt: 'attManWorkTypeSel', machine: 'attManWorkItemSel', shift: 'attManShiftSel' })}
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-4">
                  <div class="d-flex justify-content-between align-items-center">
                    <label class="form-label small fw-semibold mb-1">Department (Changeable)</label>
                    <button type="button" class="btn btn-xs btn-link p-0 mb-1 fw-semibold" data-open-quick-master="department" style="font-size:11px;">+ Add/Edit</button>
                  </div>
                  <select id="attManDeptSel" class="form-select form-select-sm">${deptOptionsHtml(false)}</select>
                </div>
                <div class="col-md-4">
                  <div class="d-flex justify-content-between align-items-center gap-1">
                    <label class="form-label small fw-semibold mb-1">Machine / Clerical Work</label>
                    <div class="d-flex align-items-center gap-2 mb-1">
                      <button type="button" class="btn btn-xs btn-link p-0 fw-semibold" data-open-quick-master="machine" style="font-size:11px;">+ Add/Edit</button>
                      <label class="small text-muted mb-0" style="font-size:11px;cursor:pointer;"><input type="checkbox" id="attManAllMachinesChk" class="form-check-input me-1">All</label>
                    </div>
                  </div>
                  <select id="attManWorkItemSel" class="form-select form-select-sm">
                    ${workOpts.machines.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join('')}
                  </select>
                </div>
                <div class="col-md-4">
                  <div class="d-flex justify-content-between align-items-center">
                    <label class="form-label small fw-semibold mb-1">Designation (Changeable)</label>
                    <button type="button" class="btn btn-xs btn-link p-0 mb-1 fw-semibold" data-open-quick-master="designation" style="font-size:11px;">+ Add/Edit</button>
                  </div>
                  <select id="attManDesigSel" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select>
                </div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-3">
                  <label class="form-label small fw-semibold">Work Type</label>
                  <select id="attManWorkTypeSel" class="form-select form-select-sm">
                    <option value="Machine">Machine</option>
                    <option value="Clerical Work">Clerical Work</option>
                  </select>
                </div>
                <div class="col-md-3">
                  <label class="form-label small fw-semibold">Punch Type</label>
                  <select id="attManTypeSel" class="form-select form-select-sm">
                    <option value="CHECK_IN">CHECK_IN</option>
                    <option value="CHECK_OUT">CHECK_OUT</option>
                  </select>
                </div>
                <div class="col-md-3">
                  <label class="form-label small fw-semibold">Hours of Duty (Default 12h)</label>
                  <input id="attManDutyHoursIn" type="number" step="0.5" min="0.5" max="24" class="form-control form-control-sm" value="12">
                  <div class="d-flex gap-1 mt-1">
                    <button type="button" class="btn btn-outline-secondary btn-xs att-hrs-preset" data-hrs="4">4h</button>
                    <button type="button" class="btn btn-outline-secondary btn-xs att-hrs-preset" data-hrs="8">8h</button>
                    <button type="button" class="btn btn-outline-secondary btn-xs att-hrs-preset" data-hrs="10">10h</button>
                    <button type="button" class="btn btn-outline-secondary btn-xs att-hrs-preset" data-hrs="12">12h</button>
                  </div>
                </div>
                <div class="col-md-3">
                  <label class="form-label small fw-semibold">Location / Floor</label>
                  <input id="attManLocIn" class="form-control form-control-sm" value="Supervisor Desk (JMFU2)">
                </div>
              </div>
            </div>
            <div class="modal-footer justify-content-between">
              <a href="attendance-logs.html" class="btn btn-sm btn-outline-dark">Final Manual Punching Page &rarr;</a>
              <div class="d-flex gap-2">
                <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('attManualPunchModal')">Cancel</button>
                <button type="button" id="btnSaveAttManualPunch" class="btn btn-sm btn-primary">Record Manual Punch</button>
              </div>
            </div>
          </div></div>
        </div>
        <div class="modal fade" id="attAddEmpModal" tabindex="-1" style="z-index:1060;">
          <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
            <div class="modal-header">
              <h5 class="modal-title fw-bold">Add / Onboard Employee (Photo + Aadhaar Auto-Extract)</h5>
              <button type="button" class="btn-close" data-bs-dismiss="modal" onclick="AlgorisePages.closeModal('attAddEmpModal')"></button>
            </div>
            <div class="modal-body">
              <div class="row g-2 mb-2 p-2 rounded border bg-light align-items-center">
                <div class="col-auto text-center">
                  <div id="attAddPhotoPreviewBox" style="width:68px;height:68px;border-radius:10px;background:#e2e8f0;display:flex;align-items:center;justify-content:center;overflow:hidden;border:2px solid #cbd5e1;">
                    <span class="small text-muted fw-bold" style="font-size:10px;">Photo</span>
                  </div>
                  <div class="d-flex flex-column gap-1 mt-1">
                    <label class="btn btn-xs btn-outline-primary mb-0 py-0 px-1" style="cursor:pointer;font-size:10px;">
                      Upload Photo
                      <input type="file" id="attAddPhotoFile" accept="image/*" class="d-none">
                    </label>
                    <button type="button" id="btnAttAddRemovePhoto" class="btn btn-xs btn-outline-danger py-0 px-1" style="font-size:10px;display:none;">Remove</button>
                  </div>
                </div>
                <div class="col">
                  <div class="row g-2">
                    <div class="col-md-6">
                      <label class="form-label small fw-semibold mb-1">1. Upload Aadhaar FRONT (Photo, Name, DOB) *</label>
                      <input type="file" id="attAddAadhaarFront" accept="image/*,.pdf" class="form-control form-control-sm">
                    </div>
                    <div class="col-md-6">
                      <label class="form-label small fw-semibold mb-1">2. Upload Aadhaar BACK (Address, S/O)</label>
                      <input type="file" id="attAddAadhaarBack" accept="image/*,.pdf" class="form-control form-control-sm">
                    </div>
                  </div>
                </div>
                <div class="col-12 mt-1" id="attAddOcrStatus"></div>
                <div class="col-12 mt-1" id="attAddFilePreview"></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-6">
                  <label class="form-label small fw-semibold">12-Digit Aadhaar Number *</label>
                  <input id="attAddAadhaarNum" maxlength="14" class="form-control form-control-sm font-monospace" placeholder="8573 7919 0767">
                </div>
                <div class="col-md-6">
                  <label class="form-label small fw-semibold">Employee ID (Full 12-Digit Aadhaar)</label>
                  <input id="attAddEmpCode" readonly class="form-control form-control-sm font-monospace bg-light" placeholder="Auto 12-Digit ID">
                </div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-4"><label class="form-label small fw-semibold">First Name *</label><input id="attAddFirst" class="form-control form-control-sm" placeholder="First"></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Middle Name</label><input id="attAddMiddle" class="form-control form-control-sm" placeholder="Middle Name"></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Last Name</label><input id="attAddLast" class="form-control form-control-sm" placeholder="Surname"></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-4"><label class="form-label small fw-semibold">Department</label><select id="attAddDept" class="form-select form-select-sm">${deptOptionsHtml(false)}</select></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Machine Working On / Clerical Work</label><select id="attAddWorkItem" class="form-select form-select-sm">${workSelectHtml('Folding Line 1')}</select></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Designation</label><select id="attAddDesig" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-3"><label class="form-label small fw-semibold">DOB</label><input id="attAddDob" class="form-control form-control-sm" placeholder="01/01/1994"></div>
                <div class="col-md-2"><label class="form-label small fw-semibold">Age</label><input type="number" id="attAddAge" class="form-control form-control-sm" value="30"></div>
                <div class="col-md-3"><label class="form-label small fw-semibold">Gender</label><select id="attAddGender" class="form-select form-select-sm"><option value="">Auto</option><option>Male</option><option>Female</option><option>Other</option></select></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Initial Duty Hours (Today)</label><input id="attAddDutyHours" type="number" step="0.5" min="0" max="24" class="form-control form-control-sm" value="12"></div>
              </div>
              <div class="row g-2">
                <div class="col-md-5"><label class="form-label small fw-semibold">Father / Guardian (S/O)</label><input id="attAddFather" class="form-control form-control-sm" placeholder="S/O Name"></div>
                <div class="col-md-7"><label class="form-label small fw-semibold">Address</label><input id="attAddAddress" class="form-control form-control-sm" placeholder="Village, Post, City, PIN"></div>
              </div>
            </div>
            <div class="modal-footer justify-content-between">
              <a href="supervisor.html" class="btn btn-sm btn-outline-success">Open Supervisor Phone Onboard &rarr;</a>
              <div class="d-flex gap-2">
                <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('attAddEmpModal')">Cancel</button>
                <button type="button" id="btnSaveAttAddEmp" class="btn btn-sm btn-primary">Save Employee &amp; Mark Present</button>
              </div>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#attDeptSel').value = deptFilter;
      root.querySelector('#attDateIn').onchange = e => { selectedDate = e.target.value; render(); };
      root.querySelector('#attDeptSel').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#attSearchIn').oninput = debounce(e => {
        searchQ = e.target.value.trim().toLowerCase();
        const tb = root.querySelector('#attMusterTbody');
        if (tb) {
          tb.innerHTML = musterRowsHtml(getFiltered(), rosterMap);
          bindRowSaves();
        }
      }, 120);
      const attAddState = {};
      root.querySelector('#btnOpenAttAddEmp').onclick = () => {
        Object.keys(attAddState).forEach(k => delete attAddState[k]);
        ['attAddAadhaarNum', 'attAddEmpCode', 'attAddFirst', 'attAddMiddle', 'attAddLast', 'attAddDob', 'attAddFather', 'attAddAddress'].forEach(id => {
          const el = root.querySelector('#' + id);
          if (el) el.value = '';
        });
        root.querySelector('#attAddAge').value = 30;
        root.querySelector('#attAddGender').value = '';
        root.querySelector('#attAddDutyHours').value = 12;
        root.querySelector('#attAddOcrStatus').innerHTML = '';
        root.querySelector('#attAddFilePreview').innerHTML = '';
        root.querySelector('#attAddPhotoPreviewBox').innerHTML = '<span class="small text-muted fw-bold" style="font-size:10px;">Photo</span>';
        bindPhotoUploadInput(root.querySelector('#attAddPhotoFile'), root.querySelector('#attAddPhotoPreviewBox'), attAddState, root.querySelector('#btnAttAddRemovePhoto'));
        bindAadhaarUploader({
          root,
          fileId: 'attAddAadhaarFront',
          backFileId: 'attAddAadhaarBack',
          numId: 'attAddAadhaarNum',
          codeId: 'attAddEmpCode',
          firstNameId: 'attAddFirst',
          middleNameId: 'attAddMiddle',
          lastNameId: 'attAddLast',
          dobId: 'attAddDob',
          ageId: 'attAddAge',
          genderId: 'attAddGender',
          fatherId: 'attAddFather',
          addressId: 'attAddAddress',
          photoPreviewId: 'attAddPhotoPreviewBox',
          previewId: 'attAddFilePreview',
          statusId: 'attAddOcrStatus',
          state: attAddState
        });
        openModal('attAddEmpModal');
      };
      root.querySelector('#btnSaveAttAddEmp').onclick = () => {
        const firstName = root.querySelector('#attAddFirst').value.trim();
        const middleName = root.querySelector('#attAddMiddle').value.trim();
        const lastName = root.querySelector('#attAddLast').value.trim();
        const fullName = [firstName, middleName, lastName].filter(Boolean).join(' ').toUpperCase();
        if (!fullName) { toast('Please enter or OCR-scan Employee Name.', 'warning'); return; }
        const workEl = root.querySelector('#attAddWorkItem');
        const selOpt = workEl.options[workEl.selectedIndex];
        const workType = (selOpt && selOpt.dataset.wt) || (workEl.value.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
        const res = AlgoriseAttendance.upsertEmployeeWithAadhaar({
          aadhaarNumber: root.querySelector('#attAddAadhaarNum').value,
          fileName: attAddState.fileName,
          fileType: attAddState.fileType,
          fileDataUrl: attAddState.fileDataUrl,
          backFileName: attAddState.backFileName,
          backFileType: attAddState.backFileType,
          backFileDataUrl: attAddState.backFileDataUrl,
          photoDataUrl: attAddState.photoDataUrl || '',
          firstName,
          middleName,
          lastName,
          employee: fullName,
          dob: root.querySelector('#attAddDob').value || attAddState.dob || '',
          age: Number(root.querySelector('#attAddAge').value || attAddState.age || 30),
          gender: root.querySelector('#attAddGender').value || attAddState.gender || '',
          fatherName: root.querySelector('#attAddFather').value || attAddState.fatherName || '',
          address: root.querySelector('#attAddAddress').value || attAddState.address || '',
          dept: root.querySelector('#attAddDept').value,
          designation: root.querySelector('#attAddDesig').value,
          workType,
          machineOrWork: workEl.value,
          basic: 13500
        });
        if (res.error) { toast(res.message, 'danger'); return; }
        const dutyHours = Number(root.querySelector('#attAddDutyHours').value || 12);
        AlgoriseAttendance.markMuster(res.code, {
          dept: res.dept, designation: res.designation,
          workType, machineOrWork: workEl.value, dutyHours, status: 'Present', source: 'Aadhaar Onboarding'
        }, selectedDate);
        closeModal('attAddEmpModal');
        toast(`Added ${res.employee} (ID: ${res.code}) with extracted photo & Aadhaar details!`, 'success');
        render();
      };

      root.querySelector('#btnOpenAttManualPunch').onclick = () => {
        const sIn = root.querySelector('#attManEmpSelSearch');
        if (sIn && sIn.value) {
          sIn.value = '';
          sIn.dispatchEvent(new Event('input', { bubbles: true }));
        }
        syncEmployeePickerSelection(root.querySelector('#attManEmpSel'));
        root.querySelector('#attManDutyHoursIn').value = 12;
        openModal('attManualPunchModal');
        setTimeout(() => { if (sIn) sIn.focus(); }, 180);
      };

      const wtSel = root.querySelector('#attManWorkTypeSel');
      const wiSel = root.querySelector('#attManWorkItemSel');
      const deptManSel = root.querySelector('#attManDeptSel');
      const allMachChk = root.querySelector('#attManAllMachinesChk');
      function refreshAttManMachines() {
        if (!wiSel) return;
        const curVal = wiSel.value;
        wiSel.innerHTML = renderCascadedWorkOptions(
          deptManSel ? deptManSel.value : 'ALL',
          wtSel ? wtSel.value : 'Machine',
          curVal,
          allMachChk ? allMachChk.checked : false
        );
      }
      if (wtSel) wtSel.onchange = refreshAttManMachines;
      if (deptManSel) deptManSel.onchange = refreshAttManMachines;
      if (allMachChk) allMachChk.onchange = refreshAttManMachines;
      root.querySelectorAll('.att-hrs-preset').forEach(b => {
        b.onclick = () => { root.querySelector('#attManDutyHoursIn').value = b.dataset.hrs; };
      });
      root.querySelector('#btnSaveAttManualPunch').onclick = () => {
        const code = root.querySelector('#attManEmpSel').value;
        if (!code) { toast('Please search and select a valid employee.', 'warning'); return; }
        const date = root.querySelector('#attManDateIn').value || selectedDate;
        const shift = root.querySelector('#attManShiftSel').value;
        const dept = root.querySelector('#attManDeptSel').value;
        const designation = root.querySelector('#attManDesigSel').value;
        const type = root.querySelector('#attManTypeSel').value;
        const workType = root.querySelector('#attManWorkTypeSel').value;
        const machineOrWork = root.querySelector('#attManWorkItemSel').value;
        const dutyHours = Number(root.querySelector('#attManDutyHoursIn').value || 12);
        const location = root.querySelector('#attManLocIn').value;
        AlgoriseAttendance.recordPunch({
          code, date, shift, type, dept, designation, workType, machineOrWork, dutyHours,
          method: 'Manual Punch', location, bypassCooldown: true
        });
        closeModal('attManualPunchModal');
        toast(`Manual punch recorded for ${code} on ${date} (${shift}): ${dept} • ${machineOrWork} (${dutyHours}h)`, 'success');
        selectedDate = date;
        render();
      };
      bindPunchListActions(root, render);

      root.querySelector('#btnBulkPresent').onclick = () => {
        const res = AlgoriseAttendance.bulkMarkPresent(deptFilter, selectedDate);
        toast(`Marked ${res.updated} worker(s) Present for ${selectedDate}.`, 'success');
        render();
      };
      root.querySelector('#btnExportMuster').onclick = () => {
        const hdr = 'Date,Emp Code,Employee Name,Department,Work Type,Machine Or Clerical Work,Duty Hours,In Time,Out Time,OT Hours,Status,Source';
        const lines = filtered.map(r => `${selectedDate},${r.code},"${r.employee}","${r.dept}","${r.workType || 'Machine'}","${r.machineOrWork || ''}",${r.dutyHours ?? r.workedHours ?? 0},${r.inTime},${r.outTime},${r.otHours},${r.status},"${r.source}"`);
        downloadFile(`Daily_Muster_${selectedDate}.csv`, [hdr, ...lines].join('\n'));
      };
      bindRowSaves();
    }
    render();
  }

  // 2. attendance-logs.html - Final Manual Punching Page & Punch Audit Trail (Date, Shift, Edit, Delete, Name List & History)
  function mountAttendanceLogsPage(root) {
    let methodFilter = 'ALL';
    let shiftFilter = 'ALL';
    let dateFilter = new Date().toISOString().slice(0, 10);
    let searchQ = '';
    function getLiveWorkOpts() {
      return AlgoriseAttendance.getWorkOptions ? AlgoriseAttendance.getWorkOptions() : {
        machines: ['Jet Dyeing #1', 'Jet Dyeing #2', 'RBC Dyeing Line A', 'Folding Line 1', 'RO Plant & Utility', 'Boiler Utility'],
        clerical: ['Clerical Work — Office / Accounts', 'Clerical Work — Store / Dispatch', 'Clerical Work — HR / Timekeeper']
      };
    }

    function logTableRowsHtml(filtered, rosterMapLogs) {
      return filtered.map(p => {
        const wt = p.workType || 'Machine';
        const mName = p.machineOrWork || (AlgoriseAttendance.inferWorkAssignment ? AlgoriseAttendance.inferWorkAssignment(p).machineOrWork : '-');
        const dHrs = Number(p.dutyHours !== undefined ? p.dutyHours : 12);
        const rEmp = rosterMapLogs[p.code] || p;
        return `
        <tr class="alg-lazy-row">
          <td class="small fw-bold text-primary">${esc(p.id)}</td>
          <td>
            <div class="d-flex align-items-center gap-2">
              <a href="javascript:void(0)" data-emp-code="${esc(p.code)}" class="text-decoration-none">${empPhotoAvatarHtml(rEmp, 38)}</a>
              <div>
                <div class="fw-semibold">${esc(p.employee)}</div>
                <span class="algorise-emp-code-pill mt-1" data-emp-code="${esc(p.code)}">${esc(p.code)}</span>
              </div>
            </div>
          </td>
          <td class="small">
            <div class="fw-bold">${esc(p.date || '')}</div>
            <div class="text-muted" style="font-size:11px;">${esc(p.shift || 'SHIFT-1')} &bull; ${esc(p.time)}</div>
          </td>
          <td class="small">
            <div class="fw-semibold">${esc(p.dept)}</div>
            <div class="text-muted" style="font-size:11px;">${esc(p.designation || 'Operator')}</div>
          </td>
          <td class="small">
            <span class="badge ${wt === 'Clerical Work' ? 'bg-info text-dark' : 'bg-dark'} me-1">${esc(wt)}</span>
            <span class="fw-semibold">${esc(mName)}</span>
          </td>
          <td class="small fw-bold text-primary tabular-nums">${dHrs.toFixed(1)} hrs</td>
          <td class="small">
            <span class="badge ${p.type === 'CHECK_OUT' ? 'bg-secondary' : 'bg-success'}">${esc(p.type)}</span>
            <div class="text-muted" style="font-size:11px;">${esc(p.method)}</div>
          </td>
          <td>
            <div class="d-flex gap-1">
              <button type="button" class="btn btn-xs btn-outline-info" data-emp-code="${esc(p.code)}">History</button>
              <button type="button" class="btn btn-xs btn-outline-primary alg-edit-punch-btn" data-punch-id="${esc(p.id)}">Edit</button>
              <button type="button" class="btn btn-xs btn-outline-danger alg-del-punch-btn" data-punch-id="${esc(p.id)}">Delete</button>
            </div>
          </td>
        </tr>`;
      }).join('') || '<tr><td colspan="8" class="text-center text-muted py-4">No punches match this filter.</td></tr>';
    }

    function render() {
      if (typeof window !== 'undefined') window._algPageRerender = render;
      const workOpts = getLiveWorkOpts();
      const rosterMapLogs = {};
      (AlgoriseAttendance.getRoster ? AlgoriseAttendance.getRoster() : []).forEach(e => { rosterMapLogs[e.code] = e; });
      const punches = AlgoriseAttendance.getPunches();
      const getFiltered = () => punches.filter(p =>
        (!dateFilter || (p.date || '') === dateFilter) &&
        (shiftFilter === 'ALL' || (p.shift || '') === shiftFilter) &&
        (methodFilter === 'ALL' || (p.method || '').toLowerCase().includes(methodFilter.toLowerCase())) &&
        (!searchQ || (p.employee || '').toLowerCase().includes(searchQ) || (p.code || '').toLowerCase().includes(searchQ) || (p.machineOrWork || '').toLowerCase().includes(searchQ))
      );
      const filtered = getFiltered();

      root.innerHTML = `
        ${breadcrumbHtml('Final Manual Punching & Attendance Logs (Date, Shift, Edit, Delete & History)')}
        ${kpiRowHtml([
          { label: 'Total Verified Punches', value: punches.length, color: '#0f172a', sub: 'Immutable SHA-256 Trail' },
          { label: 'Punched (Filtered)', value: filtered.length, color: '#0f766e', sub: `${dateFilter || 'All Dates'} • ${shiftFilter === 'ALL' ? 'All Shifts' : shiftFilter}` },
          { label: 'Check-In Events', value: filtered.filter(p => p.type === 'CHECK_IN').length, color: '#15803d', sub: 'Duty Start Gate Scans' },
          { label: 'Total Duty Hours Logged', value: filtered.reduce((s, p) => s + Number(p.dutyHours || 12), 0).toFixed(1) + 'h', color: '#2563eb', sub: 'Machine + Clerical Work' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;border-left:4px solid #2563eb !important;">
          <div class="card-body">
            <div class="d-flex justify-content-between align-items-center mb-2 flex-wrap gap-2">
              <h6 class="fw-bold mb-0">Final Manual Punching Entry (Date, Shift, Emp Code/Name, Dept, Machine, Designation &amp; Hours)</h6>
              <span class="badge bg-primary bg-opacity-10 text-primary">Syncs to Daily Muster &amp; Payroll</span>
            </div>
            <div class="row g-3 align-items-start">
              <div class="col-md-5">
                <label class="form-label small fw-semibold mb-1">Employee (Search Code / Last 4 ID or Name &bull; Live Photo)</label>
                ${empPickerHtml('inlineManEmpSel', null, true, { dept: 'inlineManDeptSel', desig: 'inlineManDesigSel', wt: 'inlineManWorkType', machine: 'inlineManWorkItem', shift: 'inlineManShift' })}
              </div>
              <div class="col-md-7">
                <div class="row g-2">
                  <div class="col-md-4">
                    <label class="form-label small fw-semibold mb-1">Date</label>
                    <input type="date" id="inlineManDate" class="form-control form-control-sm" value="${esc(dateFilter || new Date().toISOString().slice(0, 10))}">
                  </div>
                  <div class="col-md-8">
                    <label class="form-label small fw-semibold mb-1">Shift</label>
                    <select id="inlineManShift" class="form-select form-select-sm">${shiftOptionsHtml('Day Shift A (General Production)', false)}</select>
                  </div>
                  <div class="col-md-4">
                    <div class="d-flex justify-content-between align-items-center">
                      <label class="form-label small fw-semibold mb-1">Department</label>
                      <button type="button" class="btn btn-xs btn-link p-0 mb-1 fw-semibold" data-open-quick-master="department" style="font-size:11px;">+ Edit</button>
                    </div>
                    <select id="inlineManDeptSel" class="form-select form-select-sm">${deptOptionsHtml(false)}</select>
                  </div>
                  <div class="col-md-4">
                    <div class="d-flex justify-content-between align-items-center gap-1">
                      <label class="form-label small fw-semibold mb-1">Machine Name / Clerical</label>
                      <div class="d-flex align-items-center gap-2 mb-1">
                        <button type="button" class="btn btn-xs btn-link p-0 fw-semibold" data-open-quick-master="machine" style="font-size:11px;">+ Edit</button>
                        <label class="small text-muted mb-0" style="font-size:11px;cursor:pointer;"><input type="checkbox" id="inlineManAllMachinesChk" class="form-check-input me-1">All</label>
                      </div>
                    </div>
                    <select id="inlineManWorkItem" class="form-select form-select-sm">
                      ${workOpts.machines.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join('')}
                    </select>
                  </div>
                  <div class="col-md-4">
                    <div class="d-flex justify-content-between align-items-center">
                      <label class="form-label small fw-semibold mb-1">Designation / Post</label>
                      <button type="button" class="btn btn-xs btn-link p-0 mb-1 fw-semibold" data-open-quick-master="designation" style="font-size:11px;">+ Edit</button>
                    </div>
                    <select id="inlineManDesigSel" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select>
                  </div>
                  <div class="col-md-4">
                    <label class="form-label small fw-semibold mb-1">Work Type</label>
                    <select id="inlineManWorkType" class="form-select form-select-sm">
                      <option value="Machine">Machine</option>
                      <option value="Clerical Work">Clerical Work</option>
                    </select>
                  </div>
                  <div class="col-md-4">
                    <label class="form-label small fw-semibold mb-1">Hours of Duty (Default 12h)</label>
                    <div class="input-group input-group-sm">
                      <input id="inlineManDutyHours" type="number" step="0.5" min="0.5" max="24" class="form-control form-control-sm" value="12">
                      <span class="input-group-text">hrs</span>
                    </div>
                  </div>
                  <div class="col-md-4">
                    <label class="form-label small fw-semibold mb-1">Punch Type</label>
                    <select id="inlineManType" class="form-select form-select-sm">
                      <option value="CHECK_IN">CHECK_IN</option>
                      <option value="CHECK_OUT">CHECK_OUT</option>
                    </select>
                  </div>
                  <div class="col-12 d-flex flex-wrap align-items-center justify-content-between gap-2 pt-1">
                    <div class="d-flex gap-1">
                      <button type="button" class="btn btn-xs btn-outline-secondary inline-hrs-preset" data-hrs="8">8h Duty</button>
                      <button type="button" class="btn btn-xs btn-outline-secondary inline-hrs-preset" data-hrs="10">10h Duty</button>
                      <button type="button" class="btn btn-xs btn-outline-secondary inline-hrs-preset" data-hrs="12">12h Duty</button>
                    </div>
                    <button type="button" id="btnSubmitInlineManualPunch" class="btn btn-sm btn-primary fw-semibold px-4">Submit Manual Punch</button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div id="logPunchedCardsContainer">
          ${punchedNameListCardHtml(filtered, rosterMapLogs, dateFilter || 'All Dates', shiftFilter)}
        </div>
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body">
            <div class="row g-2 align-items-end">
              <div class="col-md-2">
                <label class="form-label small fw-semibold mb-1">Filter Date</label>
                <div class="input-group input-group-sm">
                  <input type="date" id="logDateIn" class="form-control form-control-sm" value="${esc(dateFilter)}">
                  <button type="button" id="btnLogAllDates" class="btn btn-outline-secondary" title="Show All Dates">All</button>
                </div>
              </div>
              <div class="col-md-3">
                <label class="form-label small fw-semibold mb-1">Filter Shift</label>
                <select id="logShiftSel" class="form-select form-select-sm">${shiftOptionsHtml(shiftFilter, true)}</select>
              </div>
              <div class="col-md-2">
                <label class="form-label small fw-semibold mb-1">Punch Source</label>
                <select id="logMethodSel" class="form-select form-select-sm">
                  <option value="ALL">All Methods</option>
                  <option value="ZKTeco">ZKTeco / Biometric</option>
                  <option value="QR">QR Scanner</option>
                  <option value="NFC">NFC Tap</option>
                  <option value="GPS">GPS Geofence</option>
                  <option value="Manual">Manual Punch / Override</option>
                  <option value="Face">Face Kiosk</option>
                </select>
              </div>
              <div class="col-md-2">
                <label class="form-label small fw-semibold mb-1">Search Emp / Code / Machine</label>
                <input type="text" id="logSearchIn" class="form-control form-control-sm" placeholder="Code, name, machine..." value="${esc(searchQ)}">
              </div>
              <div class="col-md-3 d-flex gap-1 justify-content-md-end flex-wrap">
                <button type="button" id="btnAddManualLog" class="btn btn-sm btn-outline-primary">+ Modal</button>
                <button type="button" id="btnSyncOffline" class="btn btn-sm btn-outline-warning">Sync</button>
                <button type="button" id="btnExportLogs" class="btn btn-sm btn-outline-success">CSV</button>
              </div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive alg-sticky-table" tabindex="0" role="region" aria-label="Attendance Punch Logs">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th scope="col">Punch ID</th><th scope="col">Photo &amp; Employee</th><th scope="col">Date &amp; Shift</th><th scope="col">Department</th><th scope="col">Machine / Clerical Work</th><th scope="col">Hours</th><th scope="col">Type &amp; Method</th><th scope="col">Action</th></tr>
              </thead>
              <tbody id="logTableBody">
                ${logTableRowsHtml(filtered, rosterMapLogs)}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="manualLogModal" tabindex="-1" style="z-index:1060;">
          <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Record Manual Attendance Punch</h5><button type="button" class="btn-close" data-bs-dismiss="modal" onclick="AlgorisePages.closeModal('manualLogModal')"></button></div>
            <div class="modal-body">
              <div class="row g-2 mb-2">
                <div class="col-md-4"><label class="form-label small fw-semibold">Date</label><input type="date" id="manDateIn" class="form-control form-control-sm" value="${esc(dateFilter || new Date().toISOString().slice(0, 10))}"></div>
                <div class="col-md-8"><label class="form-label small fw-semibold">Shift</label><select id="manShiftSel" class="form-select form-select-sm">${shiftOptionsHtml('Day Shift A (General Production)', false)}</select></div>
              </div>
              <div class="mb-2"><label class="form-label small fw-semibold">Employee (Code / Last 4 ID / Name &bull; Photo)</label>${empPickerHtml('manEmpSel', null, true, { dept: 'manDeptSel', desig: 'manDesigSel', wt: 'manWorkTypeSel', machine: 'manWorkItemSel', shift: 'manShiftSel' })}</div>
              <div class="row g-2 mb-2">
                <div class="col-md-4"><label class="form-label small fw-semibold">Department</label><select id="manDeptSel" class="form-select form-select-sm">${deptOptionsHtml(false)}</select></div>
                <div class="col-md-4">
                  <label class="form-label small fw-semibold">Machine Working On / Clerical Work</label>
                  <select id="manWorkItemSel" class="form-select form-select-sm">
                    ${workOpts.machines.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join('')}
                  </select>
                </div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Designation / Post</label><select id="manDesigSel" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-4">
                  <label class="form-label small fw-semibold">Work Type</label>
                  <select id="manWorkTypeSel" class="form-select form-select-sm">
                    <option value="Machine">Machine</option>
                    <option value="Clerical Work">Clerical Work</option>
                  </select>
                </div>
                <div class="col-4">
                  <label class="form-label small fw-semibold">Hours of Duty (Default 12h)</label>
                  <input id="manDutyHoursIn" type="number" step="0.5" min="0.5" max="24" class="form-control form-control-sm" value="12">
                </div>
                <div class="col-4"><label class="form-label small fw-semibold">Punch Type</label><select id="manTypeSel" class="form-select form-select-sm"><option value="CHECK_IN">CHECK_IN</option><option value="CHECK_OUT">CHECK_OUT</option></select></div>
              </div>
              <div class="mb-2"><label class="form-label small fw-semibold">Gate / Location</label><input id="manLocIn" class="form-control form-control-sm" value="HR Admin Office (JMFU2)"></div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('manualLogModal')">Cancel</button>
              <button type="button" id="btnSaveManualPunch" class="btn btn-sm btn-primary">Record Punch</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#logMethodSel').value = methodFilter;
      root.querySelector('#logShiftSel').value = shiftFilter;
      root.querySelector('#logDateIn').onchange = e => { dateFilter = e.target.value; render(); };
      root.querySelector('#btnLogAllDates').onclick = () => { dateFilter = ''; render(); };
      root.querySelector('#logShiftSel').onchange = e => { shiftFilter = e.target.value; render(); };
      root.querySelector('#logMethodSel').onchange = e => { methodFilter = e.target.value; render(); };
      root.querySelector('#logSearchIn').oninput = debounce(e => {
        searchQ = e.target.value.trim().toLowerCase();
        const nextList = getFiltered();
        const tb = root.querySelector('#logTableBody');
        const cards = root.querySelector('#logPunchedCardsContainer');
        if (tb) tb.innerHTML = logTableRowsHtml(nextList, rosterMapLogs);
        if (cards) cards.innerHTML = punchedNameListCardHtml(nextList, rosterMapLogs, dateFilter || 'All Dates', shiftFilter);
        bindPunchListActions(root, render);
      }, 120);
      root.querySelector('#btnAddManualLog').onclick = () => {
        syncEmployeePickerSelection(root.querySelector('#manEmpSel'));
        openModal('manualLogModal');
      };

      const inWt = root.querySelector('#inlineManWorkType');
      const inWi = root.querySelector('#inlineManWorkItem');
      const inDept = root.querySelector('#inlineManDeptSel');
      const inAllMach = root.querySelector('#inlineManAllMachinesChk');
      function refreshInlineMachines() {
        if (!inWi) return;
        inWi.innerHTML = renderCascadedWorkOptions(
          inDept ? inDept.value : 'ALL',
          inWt ? inWt.value : 'Machine',
          inWi.value,
          inAllMach ? inAllMach.checked : false
        );
      }
      if (inWt) inWt.onchange = refreshInlineMachines;
      if (inDept) inDept.onchange = refreshInlineMachines;
      if (inAllMach) inAllMach.onchange = refreshInlineMachines;
      syncEmployeePickerSelection(root.querySelector('#inlineManEmpSel'));
      root.querySelectorAll('.inline-hrs-preset').forEach(b => {
        b.onclick = () => { root.querySelector('#inlineManDutyHours').value = b.dataset.hrs; };
      });
      root.querySelector('#btnSubmitInlineManualPunch').onclick = () => {
        const code = root.querySelector('#inlineManEmpSel').value;
        if (!code) { toast('Please search and select a valid employee.', 'warning'); return; }
        const date = root.querySelector('#inlineManDate').value || new Date().toISOString().slice(0, 10);
        const shift = root.querySelector('#inlineManShift').value;
        const dept = root.querySelector('#inlineManDeptSel').value;
        const designation = root.querySelector('#inlineManDesigSel').value;
        const workType = root.querySelector('#inlineManWorkType').value;
        const machineOrWork = root.querySelector('#inlineManWorkItem').value;
        const dutyHours = Number(root.querySelector('#inlineManDutyHours').value || 12);
        const type = root.querySelector('#inlineManType').value;
        AlgoriseAttendance.recordPunch({
          code, date, shift, type, dept, designation, workType, machineOrWork, dutyHours,
          method: 'Manual Floor Punch', location: 'Manual Punch Console (JMFU2)', bypassCooldown: true
        });
        toast(`Manual punch saved: ${code} on ${date} (${shift}) — ${dept} • ${machineOrWork} (${dutyHours} hrs)`, 'success');
        dateFilter = date;
        render();
      };

      const modWt = root.querySelector('#manWorkTypeSel');
      const modWi = root.querySelector('#manWorkItemSel');
      if (modWt && modWi) {
        modWt.onchange = () => {
          const list = modWt.value === 'Clerical Work' ? workOpts.clerical : workOpts.machines;
          modWi.innerHTML = list.map(item => `<option value="${esc(item)}">${esc(item)}</option>`).join('');
        };
      }

      root.querySelector('#btnSyncOffline').onclick = () => {
        const res = AlgoriseAttendance.syncOfflineQueue();
        toast(`Synced ${res.synced} queued punch(es).`, 'success');
        render();
      };
      root.querySelector('#btnExportLogs').onclick = () => downloadFile('Attendance_Logs_JMFU2.csv', AlgoriseAttendance.generateLogsCsv());
      root.querySelector('#btnSaveManualPunch').onclick = () => {
        const code = root.querySelector('#manEmpSel').value;
        if (!code) { toast('Please search and select a valid employee.', 'warning'); return; }
        const date = root.querySelector('#manDateIn').value || new Date().toISOString().slice(0, 10);
        const shift = root.querySelector('#manShiftSel').value;
        const dept = root.querySelector('#manDeptSel').value;
        const designation = root.querySelector('#manDesigSel').value;
        const type = root.querySelector('#manTypeSel').value;
        const workType = root.querySelector('#manWorkTypeSel').value;
        const machineOrWork = root.querySelector('#manWorkItemSel').value;
        const dutyHours = Number(root.querySelector('#manDutyHoursIn').value || 12);
        const location = root.querySelector('#manLocIn').value;
        AlgoriseAttendance.recordPunch({
          code, date, shift, type, dept, designation, workType, machineOrWork, dutyHours,
          method: 'Manual Supervisor Override', location, bypassCooldown: true
        });
        closeModal('manualLogModal');
        toast(`Manual ${type} recorded for ${code} on ${date}: ${machineOrWork} (${dutyHours}h)`, 'success');
        dateFilter = date;
        render();
      };
      bindPunchListActions(root, render);
    }
    render();
  }

  // 3. attendance-report.html - Full Attendance Summary Table & Report Export
  function mountAttendanceReportPage(root) {
    let deptFilter = 'ALL';
    let monthFilter = '2026-12';

    function render() {
      const matrix = AlgoriseAttendance.getMonthlyMatrix(monthFilter, deptFilter);
      const totPresent = matrix.reduce((s, r) => s + r.presentDays, 0);
      const totAbsent = matrix.reduce((s, r) => s + r.absentDays, 0);
      const totOt = matrix.reduce((s, r) => s + r.otHours, 0);

      root.innerHTML = `
        ${breadcrumbHtml('Attendance Summary Report')}
        ${kpiRowHtml([
          { label: 'Operators Included', value: matrix.length, color: '#0f172a', sub: `Unit Period: ${monthFilter}` },
          { label: 'Aggregate Present Days', value: totPresent.toFixed(1), color: '#15803d', sub: 'Full + Half Day Equivalent' },
          { label: 'Aggregate Absent Days', value: totAbsent, color: '#dc2626', sub: 'Loss of Pay (LOP) Days' },
          { label: 'Cumulative 2x OT Hours', value: totOt.toFixed(1) + ' hrs', color: '#0f766e', sub: 'Synced to Payroll' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body">
            <div class="row g-2 align-items-end">
              <div class="col-md-3">
                <label class="form-label small fw-semibold mb-1">Month</label>
                <input type="month" id="repMonthIn" class="form-control form-control-sm" value="${esc(monthFilter)}">
              </div>
              <div class="col-md-4">
                <label class="form-label small fw-semibold mb-1">Department</label>
                <select id="repDeptSel" class="form-select form-select-sm">${deptOptionsHtml(true)}</select>
              </div>
              <div class="col-md-5 d-flex gap-2 justify-content-md-end flex-wrap">
                <button type="button" id="btnPrintRep" class="btn btn-sm btn-outline-secondary" onclick="window.print()">Print Report</button>
                <button type="button" id="btnCsvRep" class="btn btn-sm btn-success">Export Report CSV</button>
              </div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Emp Code</th><th>Employee Name</th><th>Department</th><th>Present</th><th>Half Day</th><th>Absent</th><th>Week Off</th><th>Payable Days</th><th>2x OT Hours</th><th>Attendance %</th></tr>
              </thead>
              <tbody>
                ${matrix.map(r => {
                  const pct = ((r.presentDays + r.weekOffs) / r.daysInMonth * 100).toFixed(1);
                  return `<tr>
                    <td class="fw-bold text-primary small">${esc(r.code)}</td>
                    <td class="fw-semibold">${esc(r.employee)}</td>
                    <td class="small">${esc(r.dept)}</td>
                    <td class="text-success fw-bold">${r.presentDays}</td>
                    <td class="text-warning">${r.halfDays}</td>
                    <td class="text-danger fw-bold">${r.absentDays}</td>
                    <td>${r.weekOffs}</td>
                    <td class="fw-bold">${r.payableDays} / ${r.daysInMonth}</td>
                    <td class="fw-bold text-primary">${r.otHours} hrs</td>
                    <td><span class="badge ${Number(pct) >= 90 ? 'bg-success' : 'bg-warning text-dark'}">${pct}%</span></td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#repDeptSel').value = deptFilter;
      root.querySelector('#repMonthIn').onchange = e => { monthFilter = e.target.value || '2026-12'; render(); };
      root.querySelector('#repDeptSel').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#btnCsvRep').onclick = () => downloadFile(`Attendance_Report_${monthFilter}.csv`, AlgoriseAttendance.generateMonthlyCsv(monthFilter, deptFilter));
    }
    render();
  }

  // 4. monthly-report.html - Interactive 31-Day Muster & Form 28 Grid
  function mountMonthlyReportPage(root) {
    let yearMonth = '2026-12';
    let deptFilter = 'ALL';

    function render() {
      const matrix = AlgoriseAttendance.getMonthlyMatrix(yearMonth, deptFilter);
      const daysInMonth = matrix[0] ? matrix[0].daysInMonth : 31;
      const dayCols = Array.from({ length: daysInMonth }, (_, i) => i + 1);

      root.innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-3 bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
          <div>
            <h1 class="text-lg font-extrabold text-slate-900">Monthly Status Report &amp; Form 28 Muster</h1>
            <p class="text-xs text-slate-500">Live 31-day attendance grid synced with Daily Muster, QR, NFC, ZKTeco ADMS &amp; GPS logs</p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <input type="month" id="monMonthIn" value="${esc(yearMonth)}" class="border border-slate-300 rounded-lg px-2.5 py-1.5 text-xs font-semibold">
            <select id="monDeptSel" class="border border-slate-300 rounded-lg px-2.5 py-1.5 text-xs font-semibold">${deptOptionsHtml(true)}</select>
            <button type="button" onclick="window.print()" class="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold hover:bg-slate-50">Print Form 28</button>
            <button type="button" id="btnExportMon" class="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700">Export Muster CSV</button>
          </div>
        </div>
        <div class="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div class="overflow-x-auto">
            <table class="w-full text-[11px] text-left border-collapse">
              <thead class="bg-slate-100 text-slate-700 font-bold">
                <tr>
                  <th class="p-2 border border-slate-200 sticky left-0 bg-slate-100 z-10 min-w-[180px]">Operator</th>
                  <th class="p-2 border border-slate-200">Dept</th>
                  ${dayCols.map(d => `<th class="p-1 border border-slate-200 text-center min-w-[24px]">${d}</th>`).join('')}
                  <th class="p-2 border border-slate-200 text-center bg-emerald-50">P</th>
                  <th class="p-2 border border-slate-200 text-center bg-rose-50">A</th>
                  <th class="p-2 border border-slate-200 text-center bg-blue-50">OT</th>
                  <th class="p-2 border border-slate-200 text-center font-extrabold">Payable</th>
                </tr>
              </thead>
              <tbody>
                ${matrix.map(r => `
                  <tr class="hover:bg-slate-50">
                    <td class="p-2 border border-slate-200 sticky left-0 bg-white font-semibold text-slate-900">
                      ${esc(r.employee)} <span class="text-[10px] text-blue-600 font-mono">(${esc(r.code)})</span>
                    </td>
                    <td class="p-2 border border-slate-200 text-slate-600 whitespace-nowrap">${esc(r.dept)}</td>
                    ${r.days.map(m => {
                      const cls = m === 'P' ? 'text-emerald-700 bg-emerald-50 font-bold' :
                                  m === 'A' ? 'text-rose-700 bg-rose-50 font-bold' :
                                  m === 'HD' ? 'text-amber-700 bg-amber-50 font-bold' :
                                  'text-blue-700 bg-blue-50';
                      return `<td class="p-1 border border-slate-200 text-center ${cls}">${m}</td>`;
                    }).join('')}
                    <td class="p-2 border border-slate-200 text-center font-bold text-emerald-700">${r.presentDays}</td>
                    <td class="p-2 border border-slate-200 text-center font-bold text-rose-700">${r.absentDays}</td>
                    <td class="p-2 border border-slate-200 text-center font-bold text-blue-700">${r.otHours}h</td>
                    <td class="p-2 border border-slate-200 text-center font-extrabold text-slate-900">${r.payableDays}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#monDeptSel').value = deptFilter;
      root.querySelector('#monMonthIn').onchange = e => { yearMonth = e.target.value || '2026-12'; render(); };
      root.querySelector('#monDeptSel').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#btnExportMon').onclick = () => downloadFile(`Monthly_Form28_${yearMonth}.csv`, AlgoriseAttendance.generateMonthlyCsv(yearMonth, deptFilter));
    }
    render();
  }

  // 5. biometric-devices.html - ZKTeco / eSSL / Matrix ADMS Device Fleet + Live Sync
  function mountBiometricDevicesPage(root) {
    function render() {
      const devices = AlgoriseAttendance.getDevices();
      const pendingTot = devices.reduce((s, d) => s + Number(d.pendingLogs || 0), 0);

      root.innerHTML = `
        ${breadcrumbHtml('Biometric Hardware Devices (ZKTeco ADMS / eSSL / Matrix)')}
        ${kpiRowHtml([
          { label: 'Active Terminals', value: `${devices.length} ONLINE`, color: '#15803d', sub: 'TCP/IP ADMS Protocol Active' },
          { label: 'Queued Gate Logs', value: pendingTot, color: '#d97706', sub: 'Ready to Pull into Muster' },
          { label: 'Enrolled Plant Staff', value: '493', color: '#0f172a', sub: 'Synced across JMFU2 Gates' },
          { label: 'ADMS Server Endpoint', value: '/iclock/cdata', color: '#0f766e', sub: 'Push Mode Enabled' }
        ])}
        <div class="d-flex justify-content-between align-items-center mb-3">
          <div class="small text-muted">Click <strong>Sync Device</strong> on any terminal to ingest live punches into Attendance Logs &amp; Daily Muster.</div>
          <div class="d-flex gap-2">
            <button type="button" id="btnSyncAllDev" class="btn btn-sm btn-success">Sync All Terminals</button>
            <button type="button" id="btnAddDev" class="btn btn-sm btn-primary">+ Register Terminal</button>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Device ID</th><th>Terminal Name &amp; Brand</th><th>Serial Number</th><th>Local IP</th><th>Users</th><th>Pending Logs</th><th>Last Sync</th><th>Status</th><th>Action</th></tr>
              </thead>
              <tbody>
                ${devices.map(d => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(d.id)}</td>
                    <td><div class="fw-semibold">${esc(d.name)}</div><div class="text-muted small">${esc(d.brand)} &bull; ${esc(d.branch)}</div></td>
                    <td class="font-monospace small">${esc(d.serial)}</td>
                    <td class="font-monospace small">${esc(d.ip)}</td>
                    <td class="fw-semibold">${d.users}</td>
                    <td><span class="badge ${d.pendingLogs > 0 ? 'bg-warning text-dark' : 'bg-secondary'}">${d.pendingLogs} queued</span></td>
                    <td class="small">${esc(d.lastSync)}</td>
                    <td><span class="badge bg-success">${esc(d.status)}</span></td>
                    <td><button type="button" class="btn btn-sm btn-outline-primary dev-sync-btn" data-id="${esc(d.id)}">Sync Now</button></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="addDevModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Add Biometric ADMS Terminal</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('addDevModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Device Name</label><input id="devNameIn" class="form-control form-control-sm" placeholder="e.g. Jet Dyeing Gate eSSL F22"></div>
              <div class="row g-2">
                <div class="col-6"><label class="form-label small fw-semibold">Brand / Protocol</label><select id="devBrandSel" class="form-select form-select-sm"><option>ZKTeco ADMS</option><option>eSSL Push SDK</option><option>Matrix Cosec</option></select></div>
                <div class="col-6"><label class="form-label small fw-semibold">Serial Number</label><input id="devSerialIn" class="form-control form-control-sm" placeholder="BJK19480099"></div>
              </div>
              <div class="mt-2"><label class="form-label small fw-semibold">LAN IP Address</label><input id="devIpIn" class="form-control form-control-sm" value="192.168.1.228"></div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('addDevModal')">Cancel</button>
              <button type="button" id="btnSaveDev" class="btn btn-sm btn-primary">Register Device</button>
            </div>
          </div></div>
        </div>`;

      root.querySelectorAll('.dev-sync-btn').forEach(btn => {
        btn.onclick = () => {
          const res = AlgoriseAttendance.syncDevice(btn.dataset.id);
          toast(`Pulled ${res.synced} biometric punches from ${res.device.name}`, 'success');
          render();
        };
      });
      root.querySelector('#btnSyncAllDev').onclick = () => {
        let tot = 0;
        AlgoriseAttendance.getDevices().forEach(d => { tot += AlgoriseAttendance.syncDevice(d.id).synced; });
        toast(`Synced all terminals (${tot} biometric punches recorded).`, 'success');
        render();
      };
      root.querySelector('#btnAddDev').onclick = () => openModal('addDevModal');
      root.querySelector('#btnSaveDev').onclick = () => {
        AlgoriseAttendance.addDevice({
          name: root.querySelector('#devNameIn').value || 'New Gate Terminal',
          brand: root.querySelector('#devBrandSel').value,
          serial: root.querySelector('#devSerialIn').value,
          ip: root.querySelector('#devIpIn').value
        });
        closeModal('addDevModal');
        toast('New biometric device registered.', 'success');
        render();
      };
    }
    render();
  }

  // 6. qr.html - QR Attendance Stations + Live Scan Punch Simulator
  function mountQrPage(root) {
    function qrSvg(token) {
      let cells = '';
      for (let r = 0; r < 7; r++) {
        for (let c = 0; c < 7; c++) {
          const ch = token.charCodeAt((r * 7 + c) % token.length);
          const corner = (r < 2 && c < 2) || (r < 2 && c > 4) || (r > 4 && c < 2);
          if (corner || (ch + r * 3 + c) % 2 === 0) {
            cells += `<rect x="${c * 10 + 5}" y="${r * 10 + 5}" width="8" height="8" rx="1" fill="#0f172a"/>`;
          }
        }
      }
      return `<svg width="80" height="80" viewBox="0 0 80 80" style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;">${cells}</svg>`;
    }

    function render() {
      const stations = AlgoriseAttendance.getQrStations();
      root.innerHTML = `
        ${breadcrumbHtml('QR Code Gate Attendance Stations')}
        <div class="card border-0 shadow-sm mb-4" style="border-radius:12px;">
          <div class="card-body">
            <h6 class="fw-bold mb-2">Live QR Gate Punch Action</h6>
            <div class="row g-2 align-items-end">
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">QR Station</label>
                <select id="qrStationSel" class="form-select form-select-sm">${stations.map(s => `<option value="${esc(s.id)}">${esc(s.title)} (${esc(s.token)})</option>`).join('')}</select>
              </div>
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Operator</label>
                <select id="qrEmpSel" class="form-select form-select-sm">${empOptionsHtml()}</select>
              </div>
              <div class="col-md-2"><label class="form-label small fw-semibold mb-1">Type</label>
                <select id="qrTypeSel" class="form-select form-select-sm"><option value="CHECK_IN">CHECK_IN</option><option value="CHECK_OUT">CHECK_OUT</option></select>
              </div>
              <div class="col-md-2"><button type="button" id="btnQrPunch" class="btn btn-sm btn-success w-100">Record QR Scan</button></div>
            </div>
          </div>
        </div>
        <div class="row g-3">
          ${stations.map(s => `
            <div class="col-md-6">
              <div class="card border-0 shadow-sm h-100" style="border-radius:12px;">
                <div class="card-body d-flex align-items-center gap-3">
                  ${qrSvg(s.token)}
                  <div class="flex-grow-1">
                    <div class="d-flex justify-content-between align-items-center">
                      <h6 class="fw-bold mb-1">${esc(s.title)}</h6>
                      <span class="badge bg-success">${esc(s.status)}</span>
                    </div>
                    <div class="small text-muted">${esc(s.branch)} &bull; ${esc(s.dept)}</div>
                    <div class="small font-monospace text-primary mt-1">${esc(s.token)}</div>
                    <div class="small fw-semibold mt-1">Scans Today: <span class="text-success">${s.scansToday}</span></div>
                  </div>
                </div>
              </div>
            </div>`).join('')}
        </div>`;

      root.querySelector('#btnQrPunch').onclick = () => {
        const res = AlgoriseAttendance.triggerQrPunch(
          root.querySelector('#qrStationSel').value,
          root.querySelector('#qrEmpSel').value,
          root.querySelector('#qrTypeSel').value
        );
        toast(`QR ${res.type} recorded for ${res.employee} & synced to Daily Muster.`, 'success');
        render();
      };
    }
    render();
  }

  // 7. nfc.html - NFC Card Gate Readers + Tap Simulator
  function mountNfcPage(root) {
    function render() {
      const tags = AlgoriseAttendance.getNfcTags();
      root.innerHTML = `
        ${breadcrumbHtml('NFC Badge Gate Readers')}
        <div class="card border-0 shadow-sm mb-4" style="border-radius:12px;">
          <div class="card-body">
            <h6 class="fw-bold mb-2">Tap Operator NFC Smart Card</h6>
            <div class="row g-2 align-items-end">
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">NFC Reader Node</label>
                <select id="nfcTagSel" class="form-select form-select-sm">${tags.map(t => `<option value="${esc(t.id)}">${esc(t.title)} [${esc(t.uid)}]</option>`).join('')}</select>
              </div>
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Operator</label>
                <select id="nfcEmpSel" class="form-select form-select-sm">${empOptionsHtml()}</select>
              </div>
              <div class="col-md-2"><label class="form-label small fw-semibold mb-1">Type</label>
                <select id="nfcTypeSel" class="form-select form-select-sm"><option value="CHECK_IN">CHECK_IN</option><option value="CHECK_OUT">CHECK_OUT</option></select>
              </div>
              <div class="col-md-2"><button type="button" id="btnNfcPunch" class="btn btn-sm btn-primary w-100">Tap NFC Badge</button></div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Reader ID</th><th>Reader Title</th><th>Hardware UID</th><th>Department Scope</th><th>Last Operator</th><th>Taps Today</th><th>Status</th></tr>
              </thead>
              <tbody>
                ${tags.map(t => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(t.id)}</td>
                    <td class="fw-semibold">${esc(t.title)}<div class="text-muted small">${esc(t.branch)}</div></td>
                    <td class="font-monospace small">${esc(t.uid)}</td>
                    <td class="small">${esc(t.dept)}</td>
                    <td class="small fw-semibold">${esc(t.lastEmp)}</td>
                    <td class="fw-bold text-success">${t.tapsToday}</td>
                    <td><span class="badge bg-success">${esc(t.status)}</span></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#btnNfcPunch').onclick = () => {
        const res = AlgoriseAttendance.triggerNfcPunch(
          root.querySelector('#nfcTagSel').value,
          root.querySelector('#nfcEmpSel').value,
          root.querySelector('#nfcTypeSel').value
        );
        toast(`NFC tap (${res.type}) recorded for ${res.employee}.`, 'success');
        render();
      };
    }
    render();
  }

  // 8. location-logs.html - GPS Geofence Telemetry & Field Punch
  function mountLocationLogsPage(root) {
    function render() {
      const logs = AlgoriseAttendance.getGpsLogs();
      root.innerHTML = `
        ${breadcrumbHtml('GPS & Geofence Attendance Logs')}
        ${kpiRowHtml([
          { label: 'Plant Geofence Center', value: '21.1489, 72.9712', color: '#0f172a', sub: 'Plot 17-33-37, Tantithaiya' },
          { label: 'Allowed Geofence Radius', value: '250 Meters', color: '#0f766e', sub: 'Configurable in Settings' },
          { label: 'Verified Inside Geofence', value: logs.filter(l => (l.geofence || '').includes('Inside')).length, color: '#15803d', sub: 'Matched Field & Gate Punches' },
          { label: 'Total GPS Events', value: logs.length, color: '#2563eb', sub: 'Live Mobile PWA Feed' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body">
            <div class="row g-2 align-items-end">
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Operator</label><select id="gpsEmpSel" class="form-select form-select-sm">${empOptionsHtml()}</select></div>
              <div class="col-md-2"><label class="form-label small fw-semibold mb-1">Latitude</label><input id="gpsLatIn" class="form-control form-control-sm" value="21.1490"></div>
              <div class="col-md-2"><label class="form-label small fw-semibold mb-1">Longitude</label><input id="gpsLngIn" class="form-control form-control-sm" value="72.9711"></div>
              <div class="col-md-4 d-flex gap-2">
                <button type="button" id="btnGpsPunch" class="btn btn-sm btn-primary">Record GPS Check-In</button>
                <button type="button" id="btnExportGps" class="btn btn-sm btn-outline-success">Export CSV</button>
              </div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Log ID</th><th>Employee</th><th>Department</th><th>Time</th><th>Coordinates</th><th>Distance</th><th>Geofence Status</th><th>Address</th></tr>
              </thead>
              <tbody>
                ${logs.map(l => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(l.id)}</td>
                    <td class="fw-semibold">${esc(l.employee)}<div class="text-muted small">${esc(l.empCode)}</div></td>
                    <td class="small">${esc(l.dept)}</td>
                    <td class="small">${esc(l.time)}</td>
                    <td class="font-monospace small">${esc(l.lat)}, ${esc(l.lng)}</td>
                    <td class="fw-bold">${l.distanceM}m</td>
                    <td><span class="badge ${(l.geofence || '').includes('Inside') ? 'bg-success' : 'bg-danger'}">${esc(l.geofence)}</span></td>
                    <td class="small text-muted">${esc(l.address)}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#btnGpsPunch').onclick = () => {
        const rec = AlgoriseAttendance.recordGpsPunch({
          empCode: root.querySelector('#gpsEmpSel').value,
          lat: root.querySelector('#gpsLatIn').value,
          lng: root.querySelector('#gpsLngIn').value,
          address: 'GIDC Tantithaiya, Surat'
        });
        toast(`GPS Punch verified (${rec.geofence}) for ${rec.employee}`, 'success');
        render();
      };
      root.querySelector('#btnExportGps').onclick = () => {
        const hdr = 'Log ID,Emp Code,Employee,Department,Time,Lat,Lng,Distance (m),Geofence,Address';
        const lines = AlgoriseAttendance.getGpsLogs().map(l => `${l.id},${l.empCode},"${l.employee}","${l.dept}",${l.time},${l.lat},${l.lng},${l.distanceM},"${l.geofence}","${l.address}"`);
        downloadFile('GPS_Location_Logs_JMFU2.csv', [hdr, ...lines].join('\n'));
      };
    }
    render();
  }

  // 9. office-times.html - Shifts & Factory Working Hours
  function mountOfficeTimesPage(root) {
    function render() {
      const shifts = AlgoriseAttendance.getShifts();
      root.innerHTML = `
        ${breadcrumbHtml('Shift Timings & Office Schedules')}
        <div class="d-flex justify-content-between align-items-center mb-3">
          <div class="small text-muted">Active production shifts governing Check-In grace limits, half-day cutoffs, and Sec 59 overtime rules.</div>
          <button type="button" id="btnAddShift" class="btn btn-sm btn-primary">+ Create Shift Rule</button>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>ID</th><th>Shift Name</th><th>Start Time</th><th>End Time</th><th>Shift Hours</th><th>Grace Period</th><th>OT Starts After</th><th>Week Off</th><th>Status</th></tr>
              </thead>
              <tbody>
                ${shifts.map(s => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(s.id)}</td>
                    <td class="fw-semibold">${esc(s.name)}</td>
                    <td class="fw-bold">${esc(s.inTime)}</td>
                    <td class="fw-bold">${esc(s.outTime)}</td>
                    <td>${s.workingHours} hrs</td>
                    <td>${s.graceMins} mins</td>
                    <td>${s.otAfterHours} hrs (2.0x)</td>
                    <td>${esc(s.weekOff)}</td>
                    <td><span class="badge bg-success">${s.active ? 'Active' : 'Inactive'}</span></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="shiftModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Add Production Shift</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('shiftModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Shift Title</label><input id="shNameIn" class="form-control form-control-sm" placeholder="e.g. Evening Spotting Shift"></div>
              <div class="row g-2 mb-2">
                <div class="col-6"><label class="form-label small fw-semibold">In Time</label><input type="time" id="shIn" class="form-control form-control-sm" value="14:00"></div>
                <div class="col-6"><label class="form-label small fw-semibold">Out Time</label><input type="time" id="shOut" class="form-control form-control-sm" value="22:00"></div>
              </div>
              <div class="row g-2">
                <div class="col-6"><label class="form-label small fw-semibold">Grace Mins</label><input type="number" id="shGrace" class="form-control form-control-sm" value="15"></div>
                <div class="col-6"><label class="form-label small fw-semibold">Week Off</label><input id="shOff" class="form-control form-control-sm" value="Sunday"></div>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('shiftModal')">Cancel</button>
              <button type="button" id="btnSaveShift" class="btn btn-sm btn-primary">Save Shift</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#btnAddShift').onclick = () => openModal('shiftModal');
      root.querySelector('#btnSaveShift').onclick = () => {
        AlgoriseAttendance.saveShift({
          name: root.querySelector('#shNameIn').value || 'Custom Factory Shift',
          inTime: root.querySelector('#shIn').value,
          outTime: root.querySelector('#shOut').value,
          graceMins: Number(root.querySelector('#shGrace').value || 15),
          weekOff: root.querySelector('#shOff').value || 'Sunday',
          workingHours: 8.0
        });
        closeModal('shiftModal');
        toast('Shift schedule saved.', 'success');
        render();
      };
    }
    render();
  }

  // 10. attendance-settings.html - Rules & Threshold Configurator
  function mountAttendanceSettingsPage(root) {
    const cfg = AlgoriseAttendance.getSettings();
    root.innerHTML = `
      ${breadcrumbHtml('Attendance Policy & Threshold Settings')}
      <div class="card border-0 shadow-sm" style="border-radius:12px;">
        <div class="card-body">
          <div class="row g-3">
            <div class="col-md-4"><label class="form-label small fw-semibold">Grace Period (Minutes)</label><input type="number" id="setGrace" class="form-control form-control-sm" value="${cfg.graceMinutes}"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Full Day Hours</label><input type="number" step="0.5" id="setFull" class="form-control form-control-sm" value="${cfg.fullDayHours}"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Half Day Cutoff Hours</label><input type="number" step="0.5" id="setHalf" class="form-control form-control-sm" value="${cfg.halfDayThresholdHours}"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Overtime Multiplier (Factories Act)</label><input type="number" step="0.1" id="setOt" class="form-control form-control-sm" value="${cfg.otMultiplier}"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Geofence Radius (Meters)</label><input type="number" id="setRad" class="form-control form-control-sm" value="${cfg.geofenceRadiusM}"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Anti-Duplicate Cooldown (Seconds)</label><input type="number" id="setCool" class="form-control form-control-sm" value="${cfg.cooldownSeconds}"></div>
            <div class="col-12 d-flex gap-3 flex-wrap pt-2">
              <div class="form-check form-switch"><input class="form-check-input" type="checkbox" id="setQr" ${cfg.allowQrCheckin ? 'checked' : ''}><label class="form-check-label small fw-semibold">Allow QR Gate Check-In</label></div>
              <div class="form-check form-switch"><input class="form-check-input" type="checkbox" id="setNfc" ${cfg.allowNfcCheckin ? 'checked' : ''}><label class="form-check-label small fw-semibold">Allow NFC Card Tap</label></div>
              <div class="form-check form-switch"><input class="form-check-input" type="checkbox" id="setGps" ${cfg.allowGpsCheckin ? 'checked' : ''}><label class="form-check-label small fw-semibold">Allow GPS Mobile Check-In</label></div>
            </div>
            <div class="col-12 pt-2">
              <button type="button" id="btnSaveAttCfg" class="btn btn-primary btn-sm">Save Attendance Policy</button>
            </div>
          </div>
        </div>
      </div>`;
    root.querySelector('#btnSaveAttCfg').onclick = () => {
      AlgoriseAttendance.saveSettings({
        graceMinutes: Number(root.querySelector('#setGrace').value),
        fullDayHours: Number(root.querySelector('#setFull').value),
        halfDayThresholdHours: Number(root.querySelector('#setHalf').value),
        otMultiplier: Number(root.querySelector('#setOt').value),
        geofenceRadiusM: Number(root.querySelector('#setRad').value),
        cooldownSeconds: Number(root.querySelector('#setCool').value),
        allowQrCheckin: root.querySelector('#setQr').checked,
        allowNfcCheckin: root.querySelector('#setNfc').checked,
        allowGpsCheckin: root.querySelector('#setGps').checked
      });
      toast('Attendance policy & thresholds updated.', 'success');
    };
  }

  // 11. daily-credit.html - Live Machine Allocation & Daily Wage Credits (Zero zeros!)
  function mountDailyCreditPage(root) {
    let selectedDate = new Date().toISOString().slice(0, 10);
    let deptFilter = 'ALL';

    function render() {
      const rows = AlgoriseAttendance.getDailyCredits(selectedDate).filter(r => deptFilter === 'ALL' || r.dept === deptFilter);
      const totMachines = rows.reduce((s, r) => s + r.uniqueMachines, 0);
      const totCredits = rows.reduce((s, r) => s + r.dayCredit, 0);
      const totAmt = rows.reduce((s, r) => s + r.totalAmount, 0);

      root.innerHTML = `
        ${breadcrumbHtml('Daily Machine & Wage Credit Summary')}
        ${kpiRowHtml([
          { label: 'Active Machine Allocations', value: totMachines, color: '#0f172a', sub: 'RBC, Jet, Drum & Folding' },
          { label: 'Total Day Credits', value: totCredits.toFixed(2), color: '#15803d', sub: 'Live Synced from Muster' },
          { label: 'Daily Direct Wage Cost', value: fmtInr(totAmt), color: '#0f766e', sub: 'Includes 2x OT Incentive' },
          { label: 'Date / Branch', value: selectedDate, color: '#2563eb', sub: 'Unit JMFU2 Surat' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body row g-2 align-items-end">
            <div class="col-md-3"><label class="form-label small fw-semibold mb-1">Date</label><input type="date" id="crdDate" class="form-control form-control-sm" value="${esc(selectedDate)}"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Department</label><select id="crdDept" class="form-select form-select-sm">${deptOptionsHtml(true)}</select></div>
            <div class="col-md-5 d-flex justify-content-md-end"><button type="button" id="btnExportCrd" class="btn btn-sm btn-success">Export Daily Credit CSV</button></div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Emp Code</th><th>Employee</th><th>Department</th><th>Unique Machines</th><th>Day Credit</th><th>Daily Rate</th><th>2x OT Bonus</th><th>Total Amount</th></tr>
              </thead>
              <tbody>
                ${rows.map(r => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(r.code)}</td>
                    <td class="fw-semibold">${esc(r.employee)}</td>
                    <td class="small">${esc(r.dept)}</td>
                    <td class="fw-bold">${r.uniqueMachines}</td>
                    <td><span class="badge ${r.dayCredit > 0 ? 'bg-success' : 'bg-danger'}">${r.dayCredit.toFixed(2)}</span></td>
                    <td>${fmtInr(r.dailyRate)}</td>
                    <td class="text-primary fw-semibold">${fmtInr(r.otBonus)}</td>
                    <td class="fw-bold text-success">${fmtInr(r.totalAmount)}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#crdDept').value = deptFilter;
      root.querySelector('#crdDate').onchange = e => { selectedDate = e.target.value; render(); };
      root.querySelector('#crdDept').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#btnExportCrd').onclick = () => downloadFile(`Daily_Credit_${selectedDate}.csv`, AlgoriseAttendance.generateDailyCreditCsv(selectedDate));
    }
    render();
  }

  // 12. advance-salaries.html - Saturday Kharchi & Advance Salary Management
  function mountAdvanceSalariesPage(root) {
    function render() {
      const list = AlgorisePayroll.getAdvances();
      const totApproved = list.filter(a => a.status === 'Approved').reduce((s, a) => s + a.amount, 0);
      const totPending = list.filter(a => a.status === 'Pending').reduce((s, a) => s + a.amount, 0);

      root.innerHTML = `
        ${breadcrumbHtml('Saturday Kharchi & Advance Salary Ledger')}
        ${kpiRowHtml([
          { label: 'Approved Kharchi Recovery', value: fmtInr(totApproved), color: '#0f766e', sub: 'Auto-deducted in Payroll' },
          { label: 'Pending Requests', value: fmtInr(totPending), color: '#d97706', sub: 'Awaiting Approval' },
          { label: 'Total Advance Vouchers', value: list.length, color: '#0f172a', sub: 'December 2026 Cycle' },
          { label: 'Deduction Engine Sync', value: '100% Live', color: '#15803d', sub: 'Linked to payroll.html' }
        ])}
        <div class="d-flex justify-content-between align-items-center mb-3">
          <div class="small text-muted">Approving an advance automatically updates that worker's deduction &amp; Net Salary across the Payroll Console.</div>
          <div class="d-flex gap-2">
            <button type="button" id="btnAddAdv" class="btn btn-sm btn-primary">+ Give Advance / Kharchi</button>
            <button type="button" id="btnCsvAdv" class="btn btn-sm btn-outline-success">Export CSV</button>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>ID</th><th>Employee</th><th>Department</th><th>Date</th><th>Recovery Month</th><th>Reason</th><th>Amount</th><th>Status</th><th>Action</th></tr>
              </thead>
              <tbody>
                ${list.map(a => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(a.id)}</td>
                    <td class="fw-semibold">${esc(a.name)}<div class="text-muted small">${esc(a.empCode)}</div></td>
                    <td class="small">${esc(a.dept)}</td>
                    <td class="small">${esc(a.date)}</td>
                    <td class="small">${esc(a.recoveryMonth)}</td>
                    <td class="small text-muted">${esc(a.reason)}</td>
                    <td class="fw-bold">${fmtInr(a.amount)}</td>
                    <td><span class="badge ${a.status === 'Approved' ? 'bg-success' : a.status === 'Rejected' ? 'bg-danger' : 'bg-warning text-dark'}">${esc(a.status)}</span></td>
                    <td>
                      ${a.status !== 'Approved' ? `<button type="button" class="btn btn-xs btn-sm btn-success adv-act" data-id="${esc(a.id)}" data-st="Approved">Approve</button>` : ''}
                      ${a.status === 'Pending' ? `<button type="button" class="btn btn-xs btn-sm btn-outline-danger adv-act" data-id="${esc(a.id)}" data-st="Rejected">Reject</button>` : ''}
                    </td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="advModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Issue Saturday Kharchi / Advance Salary</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('advModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Employee</label><select id="advEmpSel" class="form-select form-select-sm">${empOptionsHtml()}</select></div>
              <div class="mb-2"><label class="form-label small fw-semibold">Advance Amount (₹)</label><input type="number" id="advAmtIn" class="form-control form-control-sm" value="1000"></div>
              <div class="mb-2"><label class="form-label small fw-semibold">Reason / Voucher Note</label><input id="advReasonIn" class="form-control form-control-sm" value="Saturday Kharchi Weekly Draw"></div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('advModal')">Cancel</button>
              <button type="button" id="btnSaveAdv" class="btn btn-sm btn-primary">Approve &amp; Deduct in Payroll</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#btnAddAdv').onclick = () => openModal('advModal');
      root.querySelector('#btnSaveAdv').onclick = () => {
        AlgorisePayroll.addAdvance({
          empCode: root.querySelector('#advEmpSel').value,
          amount: Number(root.querySelector('#advAmtIn').value || 500),
          reason: root.querySelector('#advReasonIn').value,
          status: 'Approved'
        });
        closeModal('advModal');
        toast('Advance saved & synced to Payroll Net Salary!', 'success');
        render();
      };
      root.querySelectorAll('.adv-act').forEach(b => {
        b.onclick = () => {
          AlgorisePayroll.updateAdvanceStatus(b.dataset.id, b.dataset.st);
          toast(`Advance ${b.dataset.id} marked ${b.dataset.st} & Payroll recalculated.`, 'success');
          render();
        };
      });
      root.querySelector('#btnCsvAdv').onclick = () => {
        const hdr = 'ID,Emp Code,Employee,Department,Date,Recovery Month,Reason,Amount,Status';
        const lines = AlgorisePayroll.getAdvances().map(a => `${a.id},${a.empCode},"${a.name}","${a.dept}",${a.date},"${a.recoveryMonth}","${a.reason}",${a.amount},${a.status}`);
        downloadFile('Advance_Salary_Kharchi.csv', [hdr, ...lines].join('\n'));
      };
    }
    render();
  }

  // 13. tax-report.html - Section 115BAC Income Tax & Form 16 Part B Register
  function mountTaxReportPage(root) {
    let fy = '2026-27';
    let deptFilter = 'ALL';

    function render() {
      const rows = AlgorisePayroll.getTaxReport(fy).filter(r => deptFilter === 'ALL' || r.dept === deptFilter);
      const totAnnualGross = rows.reduce((s, r) => s + r.annualGross, 0);
      const totAnnualTax = rows.reduce((s, r) => s + r.annualTax, 0);
      const exemptCnt = rows.filter(r => r.annualTax === 0).length;

      root.innerHTML = `
        ${breadcrumbHtml('TDS & Income Tax Report (Section 115BAC + Form 16)')}
        ${kpiRowHtml([
          { label: 'Annualized Payroll Taxable Base', value: fmtInr(totAnnualGross), color: '#0f172a', sub: `FY ${fy} New Regime` },
          { label: 'Standard Deduction u/s 16(ia)', value: '₹75,000', color: '#2563eb', sub: 'Applied Automatically' },
          { label: 'Rebate u/s 87A Exempt Staff', value: `${exemptCnt} / ${rows.length}`, color: '#15803d', sub: 'Net Taxable <= ₹12,00,000' },
          { label: 'Annual TDS Liability + 4% Cess', value: fmtInr(totAnnualTax), color: '#b91c1c', sub: 'Form 24Q Ready' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body row g-2 align-items-end">
            <div class="col-md-3"><label class="form-label small fw-semibold mb-1">Fiscal Year</label>
              <select id="taxFySel" class="form-select form-select-sm"><option value="2026-27">FY 2026-27 (AY 2027-28)</option><option value="2025-26">FY 2025-26 (AY 2026-27)</option></select>
            </div>
            <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Department</label><select id="taxDeptSel" class="form-select form-select-sm">${deptOptionsHtml(true)}</select></div>
            <div class="col-md-5 d-flex justify-content-md-end gap-2">
              <button type="button" id="btnCsvTax" class="btn btn-sm btn-success">Export Tax CSV</button>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Emp Code</th><th>Employee &amp; PAN</th><th>Department</th><th>Annual Gross</th><th>Std Deduction</th><th>Taxable Income</th><th>Sec 87A Rebate</th><th>Annual Tax</th><th>Monthly TDS</th><th>Form 16</th></tr>
              </thead>
              <tbody>
                ${rows.map(r => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(r.empCode)}</td>
                    <td><div class="fw-semibold">${esc(r.name)}</div><div class="font-monospace small text-muted">${esc(r.pan)}</div></td>
                    <td class="small">${esc(r.dept)}</td>
                    <td>${fmtInr(r.annualGross)}</td>
                    <td>${fmtInr(r.stdDeduction)}</td>
                    <td class="fw-semibold">${fmtInr(r.taxableIncome)}</td>
                    <td class="text-success">${fmtInr(r.rebate87A)}</td>
                    <td class="fw-bold ${r.annualTax > 0 ? 'text-danger' : 'text-success'}">${fmtInr(r.annualTax)}</td>
                    <td class="fw-bold">${fmtInr(r.monthlyTds)}</td>
                    <td><button type="button" class="btn btn-xs btn-sm btn-outline-primary form16-btn" data-code="${esc(r.empCode)}">Download Form 16</button></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="form16Modal" tabindex="-1">
          <div class="modal-dialog modal-lg"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Form 16 Certificate Preview</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('form16Modal')"></button></div>
            <div class="modal-body" id="form16Body"></div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('form16Modal')">Close</button>
              <button type="button" class="btn btn-sm btn-primary" onclick="window.print()">Print / Save Form 16 PDF</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#taxFySel').value = fy;
      root.querySelector('#taxDeptSel').value = deptFilter;
      root.querySelector('#taxFySel').onchange = e => { fy = e.target.value; render(); };
      root.querySelector('#taxDeptSel').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#btnCsvTax').onclick = () => downloadFile(`Tax_Report_115BAC_${fy}.csv`, AlgorisePayroll.generateTaxReportCsv(fy));
      root.querySelectorAll('.form16-btn').forEach(btn => {
        btn.onclick = () => {
          const row = AlgorisePayroll.getTaxReport(fy).find(x => x.empCode === btn.dataset.code);
          if (!row) return;
          root.querySelector('#form16Body').innerHTML = AlgorisePayroll.generateForm16Html(row);
          openModal('form16Modal');
        };
      });
    }
    render();
  }

  // 14. employee-salaries.html - Editable Salary Master
  function mountEmployeeSalariesPage(root) {
    function render() {
      const records = AlgorisePayroll.getRecords();
      const sum = AlgorisePayroll.getSummary();
      root.innerHTML = `
        ${breadcrumbHtml('Employee Salary Structures & Statutory Masters')}
        ${kpiRowHtml([
          { label: 'Active Pay Structures', value: records.length, color: '#0f172a', sub: 'Configured Staff Masters' },
          { label: 'Total Monthly Gross', value: fmtInr(sum.gross), color: '#0f766e', sub: 'Basic + HRA + 2x OT + Bonus' },
          { label: 'EPF + ESIC + PT Withheld', value: fmtInr(sum.epf + sum.esic + sum.pt + sum.lwf), color: '#2563eb', sub: '100% Statutory Compliant' },
          { label: 'Monthly Net Take-Home', value: fmtInr(sum.net), color: '#15803d', sub: 'NEFT / Bank CMS Ready' }
        ])}
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Emp Code</th><th>Employee Name</th><th>Department</th><th>Base Basic</th><th>Base HRA</th><th>PF / ESIC</th><th>Gross Pay</th><th>Net Take-Home</th><th>Action</th></tr>
              </thead>
              <tbody>
                ${records.map(r => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(r.empCode)}</td>
                    <td class="fw-semibold">${esc(r.name)}<div class="text-muted small">UAN: ${esc(r.uan)}</div></td>
                    <td class="small">${esc(r.dept)}</td>
                    <td class="fw-semibold">${fmtInr(r.baseBasic)}</td>
                    <td>${fmtInr(r.baseHra)}</td>
                    <td><span class="badge bg-light text-dark border">${r.pfEligible !== false ? 'EPF 12%' : 'No EPF'} | ${r.esicEligible !== false ? 'ESIC' : 'No ESIC'}</span></td>
                    <td class="fw-semibold text-primary">${fmtInr(r.gross)}</td>
                    <td class="fw-bold text-success">${fmtInr(r.net)}</td>
                    <td><button type="button" class="btn btn-xs btn-sm btn-outline-primary edit-sal-btn" data-code="${esc(r.empCode)}">Edit Structure</button></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="editSalModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Edit Salary Structure</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('editSalModal')"></button></div>
            <div class="modal-body">
              <input type="hidden" id="esCode">
              <div class="mb-2 fw-bold text-primary" id="esName"></div>
              <div class="row g-2 mb-2">
                <div class="col-6"><label class="form-label small fw-semibold">Monthly Basic (₹)</label><input type="number" id="esBasic" class="form-control form-control-sm"></div>
                <div class="col-6"><label class="form-label small fw-semibold">Monthly HRA (₹)</label><input type="number" id="esHra" class="form-control form-control-sm"></div>
              </div>
              <div class="d-flex gap-3 mt-2">
                <div class="form-check form-switch"><input type="checkbox" id="esPf" class="form-check-input"><label class="form-check-label small fw-semibold">EPF Applicable</label></div>
                <div class="form-check form-switch"><input type="checkbox" id="esEsic" class="form-check-input"><label class="form-check-label small fw-semibold">ESIC Applicable</label></div>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('editSalModal')">Cancel</button>
              <button type="button" id="btnSaveSal" class="btn btn-sm btn-primary">Save &amp; Recalculate</button>
            </div>
          </div></div>
        </div>`;

      root.querySelectorAll('.edit-sal-btn').forEach(b => {
        b.onclick = () => {
          const rec = AlgorisePayroll.getRecords().find(x => x.empCode === b.dataset.code);
          if (!rec) return;
          root.querySelector('#esCode').value = rec.empCode;
          root.querySelector('#esName').textContent = `${rec.name} (${rec.empCode})`;
          root.querySelector('#esBasic').value = rec.baseBasic;
          root.querySelector('#esHra').value = rec.baseHra;
          root.querySelector('#esPf').checked = rec.pfEligible !== false;
          root.querySelector('#esEsic').checked = rec.esicEligible !== false;
          openModal('editSalModal');
        };
      });
      root.querySelector('#btnSaveSal').onclick = () => {
        AlgorisePayroll.updateSalaryStructure(
          root.querySelector('#esCode').value,
          root.querySelector('#esBasic').value,
          root.querySelector('#esHra').value,
          root.querySelector('#esPf').checked,
          root.querySelector('#esEsic').checked
        );
        closeModal('editSalModal');
        toast('Salary structure updated & recalculated!', 'success');
        render();
      };
    }
    render();
  }

  // 15. supervisor-payroll-sheet.html - Accurate Monthly Payroll Spreadsheet (Zero Rs 0.00s!)
  function mountSupervisorSheetPage(root) {
    let deptFilter = 'ALL';
    function render() {
      const records = AlgorisePayroll.getRecords().filter(r => deptFilter === 'ALL' || r.dept === deptFilter);
      const sum = records.reduce((a, r) => ({
        gross: a.gross + r.gross, ded: a.ded + r.deductions, net: a.net + r.net
      }), { gross: 0, ded: 0, net: 0 });

      root.innerHTML = `
        ${breadcrumbHtml('Supervisor Monthly Payroll Sheet (Verified Register)')}
        ${kpiRowHtml([
          { label: 'Operators in Sheet', value: records.length, color: '#0f172a', sub: 'Unit JMFU2 December 2026' },
          { label: 'Total Gross Earnings', value: fmtInr(sum.gross), color: '#2563eb', sub: 'Basic + HRA + 2x OT + Bonus' },
          { label: 'Total Statutory + Kharchi', value: fmtInr(sum.ded), color: '#dc2626', sub: 'EPF + ESIC + PT + LWF + Adv' },
          { label: 'Net Wage Disbursement', value: fmtInr(sum.net), color: '#15803d', sub: '100% Formula Checked' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body row g-2 align-items-end">
            <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Filter Department</label><select id="supDeptSel" class="form-select form-select-sm">${deptOptionsHtml(true)}</select></div>
            <div class="col-md-8 d-flex justify-content-md-end gap-2">
              <button type="button" onclick="window.print()" class="btn btn-sm btn-outline-secondary">Print Sheet</button>
              <button type="button" id="btnExportSupCsv" class="btn btn-sm btn-success">Download Payroll Sheet CSV</button>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Emp Code</th><th>Employee Name</th><th>Department</th><th>Days / OT</th><th>Earned Basic + HRA</th><th>OT + Bonus</th><th>Gross Salary</th><th>Deductions</th><th>Net Salary</th><th>Status</th></tr>
              </thead>
              <tbody>
                ${records.map(r => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(r.empCode)}</td>
                    <td class="fw-semibold">${esc(r.name)}</td>
                    <td class="small">${esc(r.dept)}</td>
                    <td class="small">${r.presentDays}/${r.workingDays}d <span class="text-primary">(${r.otHours}h OT)</span></td>
                    <td>${fmtInr(r.basic + r.hra)}</td>
                    <td>${fmtInr(r.otPay + r.bonus)}</td>
                    <td class="fw-semibold text-primary">${fmtInr(r.gross)}</td>
                    <td class="text-danger">${fmtInr(r.deductions)}<div class="text-muted" style="font-size:10px;">EPF ${r.epf} | ESIC ${r.esic} | PT ${r.pt} | Adv ${r.advance}</div></td>
                    <td class="fw-bold text-success">${fmtInr(r.net)}</td>
                    <td><span class="badge bg-success">${esc(r.status)}</span></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#supDeptSel').value = deptFilter;
      root.querySelector('#supDeptSel').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#btnExportSupCsv').onclick = () => downloadFile('Supervisor_Payroll_Sheet_JMFU2.csv', AlgorisePayroll.generateSupervisorSheetCsv(records));
    }
    render();
  }

  // 16. employee-loans.html - Staff Loans & EMI Ledger
  function mountEmployeeLoansPage(root) {
    function render() {
      const loans = AlgorisePayroll.getLoans();
      const totOut = loans.reduce((s, l) => s + l.remaining, 0);
      root.innerHTML = `
        ${breadcrumbHtml('Employee Loans & EMI Deductions')}
        ${kpiRowHtml([
          { label: 'Active Staff Loans', value: loans.filter(l => l.status === 'Active').length, color: '#0f172a', sub: 'Interest-Free Welfare Loans' },
          { label: 'Total Outstanding Principal', value: fmtInr(totOut), color: '#b91c1c', sub: 'Remaining EMI Balance' },
          { label: 'Monthly EMI Recovery', value: fmtInr(loans.filter(l => l.status === 'Active').reduce((s, l) => s + l.emi, 0)), color: '#0f766e', sub: 'Payroll Auto-Deduction' },
          { label: 'Closed Loans', value: loans.filter(l => l.status === 'Closed').length, color: '#15803d', sub: '100% Settled' }
        ])}
        <div class="d-flex justify-content-end mb-3">
          <button type="button" id="btnAddLoan" class="btn btn-sm btn-primary">+ Sanction Staff Loan</button>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light"><tr><th>Loan ID</th><th>Employee</th><th>Principal</th><th>Tenure / EMI</th><th>Paid EMIs</th><th>Remaining</th><th>Status</th><th>Action</th></tr></thead>
              <tbody>
                ${loans.map(l => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(l.id)}</td>
                    <td class="fw-semibold">${esc(l.name)}<div class="text-muted small">${esc(l.empCode)} &bull; ${esc(l.reason)}</div></td>
                    <td class="fw-bold">${fmtInr(l.amount)}</td>
                    <td class="small">${l.tenureMonths}m @ ${fmtInr(l.emi)}/mo</td>
                    <td>${l.paidEmis} / ${l.tenureMonths}</td>
                    <td class="fw-bold ${l.remaining > 0 ? 'text-danger' : 'text-success'}">${fmtInr(l.remaining)}</td>
                    <td><span class="badge ${l.status === 'Active' ? 'bg-primary' : 'bg-success'}">${esc(l.status)}</span></td>
                    <td>${l.status === 'Active' ? `<button type="button" class="btn btn-xs btn-sm btn-outline-success loan-emi-btn" data-id="${esc(l.id)}">Record EMI</button>` : 'Settled'}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="loanModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Sanction Staff Welfare Loan</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('loanModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Employee</label><select id="lnEmp" class="form-select form-select-sm">${empOptionsHtml()}</select></div>
              <div class="row g-2 mb-2">
                <div class="col-6"><label class="form-label small fw-semibold">Loan Amount (₹)</label><input type="number" id="lnAmt" class="form-control form-control-sm" value="10000"></div>
                <div class="col-6"><label class="form-label small fw-semibold">Tenure (Months)</label><input type="number" id="lnTen" class="form-control form-control-sm" value="10"></div>
              </div>
              <div class="mb-2"><label class="form-label small fw-semibold">Purpose</label><input id="lnReason" class="form-control form-control-sm" value="Medical / Housing Advance Loan"></div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('loanModal')">Cancel</button>
              <button type="button" id="btnSaveLoan" class="btn btn-sm btn-primary">Sanction Loan</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#btnAddLoan').onclick = () => openModal('loanModal');
      root.querySelectorAll('.loan-emi-btn').forEach(b => {
        b.onclick = () => {
          AlgorisePayroll.recordEmiPayment(b.dataset.id);
          toast('EMI installment posted.', 'success');
          render();
        };
      });
      root.querySelector('#btnSaveLoan').onclick = () => {
        const empSel = root.querySelector('#lnEmp');
        const label = empSel.options[empSel.selectedIndex].text.split('—')[1] || empSel.value;
        AlgorisePayroll.addLoan({
          empCode: empSel.value,
          name: label.trim().split('(')[0].trim(),
          amount: Number(root.querySelector('#lnAmt').value || 10000),
          tenureMonths: Number(root.querySelector('#lnTen').value || 10),
          reason: root.querySelector('#lnReason').value
        });
        closeModal('loanModal');
        toast('New staff loan sanctioned.', 'success');
        render();
      };
    }
    render();
  }

  // 17. reimbursements.html
  function mountReimbursementsPage(root) {
    function render() {
      const list = AlgorisePayroll.getReimbursements();
      root.innerHTML = `
        ${breadcrumbHtml('Employee Expense Reimbursements')}
        <div class="d-flex justify-content-end mb-3">
          <button type="button" id="btnAddRmb" class="btn btn-sm btn-primary">+ Submit Reimbursement Claim</button>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light"><tr><th>Claim ID</th><th>Employee</th><th>Category &amp; Bill No</th><th>Date</th><th>Amount</th><th>Status</th><th>Action</th></tr></thead>
              <tbody>
                ${list.map(r => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(r.id)}</td>
                    <td class="fw-semibold">${esc(r.name)}<div class="text-muted small">${esc(r.empCode)} &bull; ${esc(r.dept)}</div></td>
                    <td>${esc(r.category)} <span class="badge bg-light text-dark">${esc(r.billNo)}</span></td>
                    <td class="small">${esc(r.date)}</td>
                    <td class="fw-bold">${fmtInr(r.amount)}</td>
                    <td><span class="badge ${r.status === 'Approved' ? 'bg-success' : r.status === 'Rejected' ? 'bg-danger' : 'bg-warning text-dark'}">${esc(r.status)}</span></td>
                    <td>${r.status === 'Pending' ? `<button type="button" class="btn btn-xs btn-sm btn-success rmb-btn" data-id="${esc(r.id)}" data-st="Approved">Approve</button> <button type="button" class="btn btn-xs btn-sm btn-outline-danger rmb-btn" data-id="${esc(r.id)}" data-st="Rejected">Reject</button>` : 'Finalized'}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="rmbModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Add Reimbursement Claim</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('rmbModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Employee</label><select id="rmbEmp" class="form-select form-select-sm">${empOptionsHtml()}</select></div>
              <div class="mb-2"><label class="form-label small fw-semibold">Expense Category</label><input id="rmbCat" class="form-control form-control-sm" value="Plant Spare / Utility Expense"></div>
              <div class="mb-2"><label class="form-label small fw-semibold">Amount (₹)</label><input type="number" id="rmbAmt" class="form-control form-control-sm" value="750"></div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('rmbModal')">Cancel</button>
              <button type="button" id="btnSaveRmb" class="btn btn-sm btn-primary">Submit Claim</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#btnAddRmb').onclick = () => openModal('rmbModal');
      root.querySelectorAll('.rmb-btn').forEach(b => {
        b.onclick = () => { AlgorisePayroll.updateReimbursement(b.dataset.id, b.dataset.st); toast(`Claim ${b.dataset.id} ${b.dataset.st}.`, 'success'); render(); };
      });
      root.querySelector('#btnSaveRmb').onclick = () => {
        const sel = root.querySelector('#rmbEmp');
        const label = sel.options[sel.selectedIndex].text.split('—')[1] || sel.value;
        AlgorisePayroll.addReimbursement({
          empCode: sel.value,
          name: label.trim().split('(')[0].trim(),
          category: root.querySelector('#rmbCat').value,
          amount: Number(root.querySelector('#rmbAmt').value || 500)
        });
        closeModal('rmbModal');
        toast('Reimbursement claim submitted.', 'success');
        render();
      };
    }
    render();
  }

  // 18. tadas.html - Travel & Daily Allowances
  function mountTadasPage(root) {
    function render() {
      const list = AlgorisePayroll.getTadas();
      root.innerHTML = `
        ${breadcrumbHtml('Travel & Daily Allowances (TADA)')}
        <div class="d-flex justify-content-end mb-3">
          <button type="button" id="btnAddTada" class="btn btn-sm btn-primary">+ Log Travel Allowance (TADA)</button>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light"><tr><th>TADA ID</th><th>Employee</th><th>Travel Route</th><th>Mode</th><th>Date</th><th>Allowance</th><th>Status</th><th>Action</th></tr></thead>
              <tbody>
                ${list.map(t => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(t.id)}</td>
                    <td class="fw-semibold">${esc(t.name)}<div class="text-muted small">${esc(t.empCode)}</div></td>
                    <td class="small fw-semibold">${esc(t.route)}</td>
                    <td class="small">${esc(t.travelMode)}</td>
                    <td class="small">${esc(t.date)}</td>
                    <td class="fw-bold">${fmtInr(t.allowance)}</td>
                    <td><span class="badge ${t.status === 'Approved' ? 'bg-success' : t.status === 'Rejected' ? 'bg-danger' : 'bg-warning text-dark'}">${esc(t.status)}</span></td>
                    <td>${t.status === 'Pending' ? `<button type="button" class="btn btn-xs btn-sm btn-success td-btn" data-id="${esc(t.id)}" data-st="Approved">Approve</button> <button type="button" class="btn btn-xs btn-sm btn-outline-danger td-btn" data-id="${esc(t.id)}" data-st="Rejected">Reject</button>` : 'Finalized'}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="tadaModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Log TADA Claim</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('tadaModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Employee</label><select id="tdEmp" class="form-select form-select-sm">${empOptionsHtml()}</select></div>
              <div class="mb-2"><label class="form-label small fw-semibold">Route / Destination</label><input id="tdRoute" class="form-control form-control-sm" value="Tantithaiya -> Ring Road Textile Market"></div>
              <div class="mb-2"><label class="form-label small fw-semibold">Allowance (₹)</label><input type="number" id="tdAmt" class="form-control form-control-sm" value="650"></div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('tadaModal')">Cancel</button>
              <button type="button" id="btnSaveTd" class="btn btn-sm btn-primary">Submit TADA</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#btnAddTada').onclick = () => openModal('tadaModal');
      root.querySelectorAll('.td-btn').forEach(b => {
        b.onclick = () => { AlgorisePayroll.updateTada(b.dataset.id, b.dataset.st); toast(`TADA ${b.dataset.id} ${b.dataset.st}.`, 'success'); render(); };
      });
      root.querySelector('#btnSaveTd').onclick = () => {
        const sel = root.querySelector('#tdEmp');
        const label = sel.options[sel.selectedIndex].text.split('—')[1] || sel.value;
        AlgorisePayroll.addTada({
          empCode: sel.value,
          name: label.trim().split('(')[0].trim(),
          route: root.querySelector('#tdRoute').value,
          allowance: Number(root.querySelector('#tdAmt').value || 500)
        });
        closeModal('tadaModal');
        toast('TADA travel claim submitted.', 'success');
        render();
      };
    }
    render();
  }

  // 19. salary-components.html - Statutory Earnings & Deductions Rules
  function mountSalaryComponentsPage(root) {
    function render() {
      const comps = AlgorisePayroll.getSalaryComponents();
      root.innerHTML = `
        ${breadcrumbHtml('Salary Components & Statutory Payroll Rules')}
        <div class="d-flex justify-content-end mb-3">
          <button type="button" id="btnAddComp" class="btn btn-sm btn-primary">+ Add Custom Component</button>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light"><tr><th>Code</th><th>Component Name</th><th>Type</th><th>Formula / Basis</th><th>Configured Value</th><th>Statutory Mapping</th><th>Status</th></tr></thead>
              <tbody>
                ${comps.map(c => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(c.id)}</td>
                    <td class="fw-semibold">${esc(c.name)}</td>
                    <td><span class="badge ${c.type === 'Earning' ? 'bg-success' : 'bg-danger'}">${esc(c.type)}</span></td>
                    <td class="small">${esc(c.calcMode)}</td>
                    <td class="fw-bold">${esc(c.value)}</td>
                    <td class="small text-muted">${esc(c.statutory)}</td>
                    <td><span class="badge bg-success">${c.active ? 'Active' : 'Inactive'}</span></td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="compModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Add Salary Component</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('compModal')"></button></div>
            <div class="modal-body">
              <div class="mb-2"><label class="form-label small fw-semibold">Name</label><input id="cmpName" class="form-control form-control-sm" placeholder="e.g. Night Shift Allowance"></div>
              <div class="row g-2">
                <div class="col-6"><label class="form-label small fw-semibold">Type</label><select id="cmpType" class="form-select form-select-sm"><option>Earning</option><option>Deduction</option></select></div>
                <div class="col-6"><label class="form-label small fw-semibold">Value / Rule</label><input id="cmpVal" class="form-control form-control-sm" value="₹100 / Shift"></div>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('compModal')">Cancel</button>
              <button type="button" id="btnSaveCmp" class="btn btn-sm btn-primary">Save Component</button>
            </div>
          </div></div>
        </div>`;
      root.querySelector('#btnAddComp').onclick = () => openModal('compModal');
      root.querySelector('#btnSaveCmp').onclick = () => {
        AlgorisePayroll.saveSalaryComponent({
          name: root.querySelector('#cmpName').value || 'Shift Allowance',
          type: root.querySelector('#cmpType').value,
          calcMode: 'Attendance Linked',
          value: root.querySelector('#cmpVal').value,
          statutory: 'Included in Gross'
        });
        closeModal('compModal');
        toast('Salary component added.', 'success');
        render();
      };
    }
    render();
  }

  // 20. payroll-management.html - Payroll Control Hub & Statutory Filings
  function mountPayrollManagementPage(root) {
    function render() {
      const sum = AlgorisePayroll.getSummary();
      root.innerHTML = `
        ${breadcrumbHtml('Payroll Control Center & Compliance Hub')}
        ${kpiRowHtml([
          { label: 'Active Pay Cycle Staff', value: sum.count, color: '#0f172a', sub: 'December 2026 Processed' },
          { label: 'Gross Wage Liability', value: fmtInr(sum.gross), color: '#2563eb', sub: 'Includes 2x OT Sec 59' },
          { label: 'EPF + ESIC + PT + LWF + Adv', value: fmtInr(sum.epf + sum.esic + sum.pt + sum.lwf + sum.advance), color: '#d97706', sub: 'Auto-synced with Kharchi' },
          { label: 'Net Disbursement', value: fmtInr(sum.net), color: '#15803d', sub: 'HDFC NEFT CMS Ready' }
        ])}
        <div class="row g-3 mb-4">
          <div class="col-md-6">
            <div class="card border-0 shadow-sm h-100" style="border-radius:12px;">
              <div class="card-body">
                <h6 class="fw-bold mb-2">Statutory Compliance Exports (1-Click)</h6>
                <p class="small text-muted">Zero-error files generated directly from the live Payroll &amp; Attendance registers.</p>
                <div class="d-flex flex-wrap gap-2">
                  <button type="button" id="pmEcr" class="btn btn-sm btn-primary">EPFO ECR 2.0 (.txt)</button>
                  <button type="button" id="pmEsic" class="btn btn-sm btn-info text-white">ESIC Return (.csv)</button>
                  <button type="button" id="pmBank" class="btn btn-sm btn-success">HDFC CMS NEFT (.csv)</button>
                  <button type="button" id="pmTally" class="btn btn-sm btn-dark">Tally Prime (.xml)</button>
                </div>
              </div>
            </div>
          </div>
          <div class="col-md-6">
            <div class="card border-0 shadow-sm h-100" style="border-radius:12px;">
              <div class="card-body">
                <h6 class="fw-bold mb-2">Connected Payroll Modules</h6>
                <div class="d-flex flex-wrap gap-2">
                  <a href="payroll.html" class="btn btn-sm btn-outline-primary">Full Payroll &amp; Payslips</a>
                  <a href="advance-salaries.html" class="btn btn-sm btn-outline-success">Kharchi / Advances</a>
                  <a href="employee-salaries.html" class="btn btn-sm btn-outline-secondary">Salary Masters</a>
                  <a href="tax-report.html" class="btn btn-sm btn-outline-danger">Form 16 / Sec 115BAC</a>
                  <a href="supervisor-payroll-sheet.html" class="btn btn-sm btn-outline-dark">Supervisor Payroll Sheet</a>
                </div>
              </div>
            </div>
          </div>
        </div>`;

      root.querySelector('#pmEcr').onclick = () => downloadFile('EPFO_ECR_2_0_Dec2026.txt', AlgorisePayroll.generateEpfoEcrTxt(), 'text/plain');
      root.querySelector('#pmEsic').onclick = () => downloadFile('ESIC_Contribution_Dec2026.csv', AlgorisePayroll.generateEsicCsv());
      root.querySelector('#pmBank').onclick = () => downloadFile('HDFC_Bank_CMS_NEFT_Dec2026.csv', AlgorisePayroll.generateBankCmsCsv());
      root.querySelector('#pmTally').onclick = () => downloadFile('Tally_Payroll_Voucher_Dec2026.xml', AlgorisePayroll.generateTallyXml(), 'application/xml');
    }
    render();
  }

  // Shared Aadhaar KYC Front + Back File Reader + Auto-OCR Scanner + Photo + Full 12-Digit Auto-ID Binder
  function bindAadhaarUploader(cfg) {
    const {
      root, fileId, backFileId, numId, codeId, nameId, firstNameId, middleNameId, lastNameId,
      dobId, ageId, genderId, fatherId, addressId, photoPreviewId, previewId, statusId, state
    } = cfg;
    const fileEl = root.querySelector('#' + fileId);
    const backEl = backFileId ? root.querySelector('#' + backFileId) : null;
    const numEl = root.querySelector('#' + numId);
    const codeEl = root.querySelector('#' + codeId);
    const nameEl = nameId ? root.querySelector('#' + nameId) : null;
    const firstNameEl = firstNameId ? root.querySelector('#' + firstNameId) : null;
    const middleNameEl = middleNameId ? root.querySelector('#' + middleNameId) : null;
    const lastNameEl = lastNameId ? root.querySelector('#' + lastNameId) : null;
    const dobEl = dobId ? root.querySelector('#' + dobId) : null;
    const ageEl = ageId ? root.querySelector('#' + ageId) : null;
    const genderEl = genderId ? root.querySelector('#' + genderId) : null;
    const fatherEl = fatherId ? root.querySelector('#' + fatherId) : null;
    const addressEl = addressId ? root.querySelector('#' + addressId) : null;
    const photoPreviewEl = photoPreviewId ? root.querySelector('#' + photoPreviewId) : null;
    const previewEl = root.querySelector('#' + previewId);
    const statusEl = statusId ? root.querySelector('#' + statusId) : null;

    function syncIdFromNumber() {
      const parsed = AlgoriseAttendance.parseAadhaarInput(numEl.value);
      const clean12 = parsed.digits.slice(0, 12);
      const spaced = clean12.replace(/(\d{4})(?=\d)/g, '$1 ');
      if (numEl.value !== spaced && parsed.digits.length <= 12) numEl.value = spaced;
      state.aadhaarDigits = clean12;
      state.last4 = parsed.last4;
      if (clean12.length === 12) {
        codeEl.value = clean12;
        codeEl.classList.remove('text-muted');
        codeEl.classList.add('text-success', 'fw-bold');
      } else {
        codeEl.value = clean12;
        codeEl.classList.remove('text-success');
        codeEl.classList.add('text-muted');
      }
    }

    function renderThumbnails() {
      if (!previewEl) return;
      const cards = [];
      if (state.fileName) {
        cards.push(`
          <div class="d-flex align-items-center gap-2 p-2 rounded border bg-light flex-grow-1">
            ${state.fileDataUrl ? `<img src="${state.fileDataUrl}" style="height:52px;width:82px;object-fit:cover;border-radius:4px;border:1px solid #cbd5e1;">` : '<span class="badge bg-info">PDF</span>'}
            <div class="small"><strong class="text-success d-block">Front Card</strong>${esc(state.fileName)}</div>
          </div>`);
      }
      if (state.backFileName) {
        cards.push(`
          <div class="d-flex align-items-center gap-2 p-2 rounded border bg-light flex-grow-1">
            ${state.backFileDataUrl ? `<img src="${state.backFileDataUrl}" style="height:52px;width:82px;object-fit:cover;border-radius:4px;border:1px solid #cbd5e1;">` : '<span class="badge bg-info">PDF</span>'}
            <div class="small"><strong class="text-success d-block">Back Card</strong>${esc(state.backFileName)}</div>
          </div>`);
      }
      previewEl.innerHTML = cards.length ? `<div class="d-flex gap-2 flex-wrap">${cards.join('')}</div>` : '';
    }

    async function runOcrIfReady() {
      const fFile = fileEl && fileEl.files && fileEl.files[0];
      const bFile = backEl && backEl.files && backEl.files[0];
      if (!fFile && !bFile) return;

      if (fFile) {
        state.fileName = fFile.name;
        state.fileType = fFile.type || (fFile.name.toLowerCase().endsWith('.pdf') ? 'application/pdf' : 'image/jpeg');
      }
      if (bFile) {
        state.backFileName = bFile.name;
        state.backFileType = bFile.type || (bFile.name.toLowerCase().endsWith('.pdf') ? 'application/pdf' : 'image/jpeg');
      }

      if (typeof AlgoriseAadhaarOCR === 'undefined' && typeof document !== 'undefined') {
        if (statusEl) statusEl.innerHTML = '<span class="badge bg-warning text-dark">Loading Aadhaar OCR Engine...</span>';
        await new Promise(resolve => {
          const s = document.createElement('script');
          s.src = 'assets/vendor/aadhaar-ocr.js?v=2026122106';
          s.onload = resolve;
          s.onerror = resolve;
          document.head.appendChild(s);
        });
      }

      if (typeof AlgoriseAadhaarOCR === 'undefined') {
        renderThumbnails();
        return;
      }

      if (statusEl) {
        statusEl.innerHTML = '<span class="badge bg-warning text-dark">Scanning Aadhaar Front &amp; Back via OCR...</span>';
      }

      try {
        const res = await AlgoriseAadhaarOCR.scanFiles({
          frontFile: fFile || null,
          backFile: bFile || null,
          onProgress: msg => {
            if (statusEl) statusEl.innerHTML = `<span class="badge bg-warning text-dark">${esc(msg)}</span>`;
          }
        });

        if (res.frontPreview) state.fileDataUrl = res.frontPreview;
        if (res.backPreview) state.backFileDataUrl = res.backPreview;
        renderThumbnails();

        const filled = [];
        if (res.aadhaarNumber) {
          numEl.value = res.aadhaarNumber;
          syncIdFromNumber();
          filled.push('ID: ' + res.aadhaarNumber);
        }
        if (res.name) {
          state.name = res.name;
          if (nameEl) nameEl.value = res.name;
          filled.push(res.name);
        }
        if (res.firstName || res.name) {
          const prevFirst = firstNameEl ? firstNameEl.value.trim().toUpperCase() : '';
          const nextFirst = (res.firstName || '').trim().toUpperCase();
          const personChanged = prevFirst && nextFirst && prevFirst !== nextFirst;
          state.firstName = res.firstName || '';
          state.middleName = res.middleName || '';
          state.lastName = res.lastName || '';
          if (firstNameEl && res.firstName) firstNameEl.value = res.firstName;
          if (middleNameEl && (res.middleName || personChanged)) middleNameEl.value = res.middleName || '';
          if (lastNameEl && (res.lastName || personChanged)) lastNameEl.value = res.lastName || '';
        }
        if (res.dob && dobEl) {
          dobEl.value = res.dob;
          state.dob = res.dob;
          filled.push('DOB ' + res.dob);
        }
        if (res.age && ageEl) {
          ageEl.value = res.age;
          state.age = res.age;
        }
        if (res.gender && genderEl) {
          genderEl.value = res.gender;
          state.gender = res.gender;
        }
        if (res.fatherName && fatherEl) {
          fatherEl.value = res.fatherName;
          state.fatherName = res.fatherName;
          filled.push(res.fatherName);
        }
        if (res.address && addressEl) {
          addressEl.value = res.address;
          state.address = res.address;
        }

        const uniqueFilled = Array.from(new Set(filled));
        if (statusEl) {
          statusEl.innerHTML = uniqueFilled.length
            ? `<span class="badge bg-success">Auto-OCR Verified: ${esc(uniqueFilled.join(' • '))}</span>`
            : `<span class="badge bg-secondary">Card attached (${res.verhoeffValid ? 'Checksum OK' : 'Verify 12-digit number below'})</span>`;
        }
        if (typeof cfg.onScanDone === 'function') cfg.onScanDone(res);
      } catch (err) {
        renderThumbnails();
        if (statusEl) {
          statusEl.innerHTML = '<span class="badge bg-info text-dark">Card attached (enter/verify 12-digit Aadhaar below)</span>';
        }
      }
    }

    if (numEl) numEl.oninput = syncIdFromNumber;
    if (fileEl) fileEl.onchange = runOcrIfReady;
    if (backEl) backEl.onchange = runOcrIfReady;
    return { syncIdFromNumber };
  }

  // 21. employees.html / employee-master.html / employee-management.html
  function mountEmployeesDirectoryPage(root) {
    let deptFilter = 'ALL';
    let searchQ = '';
    let uploadState = {};

    function empRowsHtml(filtered) {
      return filtered.map(e => {
        const sBasis = e.salaryBasis || 'Per Day';
        const sRate = Number(e.salaryRate || e.basic || 520);
        const wName = e.machineOrWork || (AlgoriseAttendance.inferWorkAssignment ? AlgoriseAttendance.inferWorkAssignment(e).machineOrWork : 'Folding Line 1');
        return `
        <tr class="alg-lazy-row">
          <td>
            <span class="algorise-emp-code-pill font-monospace" data-emp-code="${esc(e.code)}">${esc(e.code)}</span>
          </td>
          <td>
            <div class="d-flex align-items-center gap-2">
              <a href="javascript:void(0)" data-emp-code="${esc(e.code)}" class="text-decoration-none">${empPhotoAvatarHtml(e, 42)}</a>
              <div>
                <div class="fw-semibold">${esc(e.employee)}</div>
                <div class="text-muted small">UAN: ${esc(e.uan || ('10123456' + String(e.code).slice(-4)))} ${e.faceEnrolled ? '<span class="badge bg-info text-dark ms-1" style="font-size:9px;">Face AI</span>' : ''}</div>
              </div>
            </div>
          </td>
          <td><div class="small fw-semibold">${esc(e.dept)}</div><div class="text-muted" style="font-size:11px;">${esc(wName)} &bull; ${esc(e.designation)}</div></td>
          <td><div class="fw-bold text-success tabular-nums">${fmtInr(sRate)} <span class="badge bg-success bg-opacity-10 text-success">${esc(sBasis)}</span></div><div class="text-muted" style="font-size:11px;">Monthly Eq: ${fmtInr(e.basic)}</div></td>
          <td class="font-monospace small">${e.aadhaarMasked ? `<span class="text-success fw-bold">${esc(e.aadhaarMasked)}</span>` : '<span class="text-warning fw-semibold">Not Linked</span>'}</td>
          <td>
            ${e.aadhaarVerified
              ? `<button type="button" class="btn btn-xs btn-sm btn-outline-success view-aadhaar-btn" data-code="${esc(e.code)}">${e.aadhaarFileName ? 'View Card (' + esc(e.aadhaarFileName) + ')' : 'Aadhaar ID Linked'}</button>`
              : `<span class="badge bg-warning text-dark">Upload Pending</span>`}
          </td>
          <td>
            <button type="button" class="btn btn-xs btn-sm ${e.aadhaarVerified ? 'btn-outline-primary' : 'btn-primary'} upload-aadhaar-btn" data-code="${esc(e.code)}">
              ${e.aadhaarVerified ? 'Update Aadhaar / Photo' : 'Upload Aadhaar & Assign ID'}
            </button>
          </td>
        </tr>`;
      }).join('') || '<tr><td colspan="7" class="text-center text-muted py-4">No employees match filter.</td></tr>';
    }

    function render() {
      if (typeof window !== 'undefined') window._algPageRerender = render;
      const roster = AlgoriseAttendance.getRoster();
      const getFiltered = () => roster.filter(e =>
        (deptFilter === 'ALL' || e.dept === deptFilter) &&
        (!searchQ || e.employee.toLowerCase().includes(searchQ) || e.code.toLowerCase().includes(searchQ) || e.dept.toLowerCase().includes(searchQ) || (e.machineOrWork || '').toLowerCase().includes(searchQ))
      );
      const filtered = getFiltered();
      const verifiedCnt = roster.filter(e => e.aadhaarVerified).length;
      const pendingCnt = roster.length - verifiedCnt;

      root.innerHTML = `
        ${breadcrumbHtml('Employee Directory & Mandatory Aadhaar KYC Registry')}
        ${kpiRowHtml([
          { label: 'Active Staff Roster', value: roster.length, color: '#0f172a', sub: 'Synced Attendance + Payroll' },
          { label: 'Aadhaar KYC Verified', value: verifiedCnt, color: '#15803d', sub: 'Full 12-Digit Aadhaar ID' },
          { label: 'Pending Aadhaar Upload', value: pendingCnt, color: pendingCnt > 0 ? '#d97706' : '#15803d', sub: 'Upload Required per Policy' },
          { label: 'Employee ID Policy', value: 'Full 12-Digit Aadhaar', color: '#2563eb', sub: 'Zero Collision (5,000+ Staff)' }
        ])}
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body row g-2 align-items-end">
            <div class="col-md-3"><label class="form-label small fw-semibold mb-1">Department</label><select id="empDirDept" class="form-select form-select-sm">${deptOptionsHtml(true)}</select></div>
            <div class="col-md-3"><label class="form-label small fw-semibold mb-1">Search Name or Full Aadhaar Emp ID</label><input id="empDirSearch" class="form-control form-control-sm" placeholder="Search operator or 12-digit ID..." value="${esc(searchQ)}"></div>
            <div class="col-md-6 d-flex justify-content-md-end gap-2 flex-wrap">
              <button type="button" id="btnEmpBulkExport" class="btn btn-sm btn-outline-primary">Export CSV</button>
              <button type="button" id="btnEmpBulkImport" class="btn btn-sm btn-outline-dark">Bulk Import CSV</button>
              <button type="button" id="btnNewEmpModal" class="btn btn-sm btn-primary">+ Add Employee</button>
              <a href="employee-create.html" class="btn btn-sm btn-outline-success">Full Form</a>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive alg-sticky-table" tabindex="0" role="region" aria-label="Employees Directory">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th scope="col">Emp ID (Full Aadhaar)</th><th scope="col">Photo &amp; Employee Name</th><th scope="col">Dept &bull; Machine &bull; Designation</th><th scope="col">Salary Per (Master)</th><th scope="col">Masked Aadhaar</th><th scope="col">Aadhaar Document</th><th scope="col">Action</th></tr>
              </thead>
              <tbody id="empDirTbody">
                ${empRowsHtml(filtered)}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="empBulkImportModal" tabindex="-1">
          <div class="modal-dialog modal-lg"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title fw-bold">1-Click Bulk Import Employees (CSV / Excel Paste)</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('empBulkImportModal')"></button></div>
            <div class="modal-body">
              <p class="small text-muted mb-2">Upload a <code>.csv</code> file or paste rows with headers: <code>Code,Employee Name,Department,Machine / Clerical,Designation,Salary Basis,Salary Rate</code></p>
              <input type="file" id="empBulkCsvFile" accept=".csv,.txt" class="form-control form-control-sm mb-2">
              <textarea id="empBulkCsvText" rows="7" class="form-control form-control-sm font-monospace" placeholder="Code,Employee Name,Department,Machine / Clerical,Designation,Salary Basis,Salary Rate&#10;123456789012,RAMESH PATEL,FOLDING,FOLDING DRESS,HELPER,Per Day,440"></textarea>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('empBulkImportModal')">Cancel</button>
              <button type="button" id="btnRunEmpBulkImport" class="btn btn-sm btn-primary fw-bold">Import &amp; Sync Roster</button>
            </div>
          </div></div>
        </div>
        <div class="modal fade" id="aadhaarOnboardModal" tabindex="-1">
          <div class="modal-dialog modal-lg"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title" id="aadhModalTitle">Upload Aadhaar Card &amp; Auto-Assign Full Aadhaar ID</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('aadhaarOnboardModal')"></button></div>
            <div class="modal-body">
              <div class="alert alert-info py-2 small mb-3">
                <strong>Policy Rule (5,000+ Staff Scale):</strong> Upload both Front &amp; Back of the Aadhaar Card — our built-in OCR automatically reads the <strong>full 12-digit Aadhaar (Employee ID)</strong>, Name, DOB, Father's Name, and Address.
              </div>
              <div class="row g-2 mb-2 p-2 rounded border bg-light align-items-center">
                <div class="col-auto text-center">
                  <div id="aoPhotoPreviewBox" style="width:68px;height:68px;border-radius:10px;background:#e2e8f0;display:flex;align-items:center;justify-content:center;overflow:hidden;border:2px solid #cbd5e1;">
                    <span class="small text-muted fw-bold" style="font-size:10px;">Photo</span>
                  </div>
                  <div class="d-flex flex-column gap-1 mt-1">
                    <label class="btn btn-xs btn-outline-primary mb-0 py-0 px-1" style="cursor:pointer;font-size:10px;">
                      Upload Photo
                      <input type="file" id="aoPhotoFile" accept="image/*" class="d-none">
                    </label>
                    <button type="button" id="btnAoRemovePhoto" class="btn btn-xs btn-outline-danger py-0 px-1" style="font-size:10px;display:none;">Remove</button>
                  </div>
                </div>
                <div class="col">
                  <div class="row g-2">
                    <div class="col-md-6">
                      <label class="form-label small fw-semibold">1. Upload Aadhaar FRONT (Photo, Name, DOB) *</label>
                      <input type="file" id="aoAadhaarFile" accept="image/*,.pdf" class="form-control form-control-sm">
                    </div>
                    <div class="col-md-6">
                      <label class="form-label small fw-semibold">2. Upload Aadhaar BACK (Address, S/O)</label>
                      <input type="file" id="aoAadhaarBackFile" accept="image/*,.pdf" class="form-control form-control-sm">
                    </div>
                  </div>
                </div>
                <div class="col-12 mt-2" id="aoOcrStatus"></div>
                <div class="col-12 mt-1" id="aoFilePreview"></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-6">
                  <label class="form-label small fw-semibold">12-Digit Aadhaar Number *</label>
                  <input id="aoAadhaarNum" maxlength="14" class="form-control form-control-sm font-monospace" placeholder="8573 7919 0767">
                </div>
                <div class="col-md-6">
                  <label class="form-label small fw-semibold">Auto Employee ID (Full 12-Digit Aadhaar)</label>
                  <input id="aoEmpCode" readonly class="form-control form-control-sm font-monospace bg-white" placeholder="Auto (12-Digit Aadhaar)">
                </div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-6"><label class="form-label small fw-semibold">Full Name *</label><input id="aoName" class="form-control form-control-sm" placeholder="Auto-filled via OCR or type"></div>
                <div class="col-md-3"><label class="form-label small fw-semibold">Salary Per (Basis)</label><select id="aoSalaryBasis" class="form-select form-select-sm"><option value="Per Month">Per Month</option><option value="Per Day">Per Day</option><option value="Per Hour">Per Hour</option></select></div>
                <div class="col-md-3"><label class="form-label small fw-semibold">Salary Rate (₹)</label><input type="number" id="aoBasic" class="form-control form-control-sm" value="13500"></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-4"><label class="form-label small fw-semibold">Department</label><select id="aoDept" class="form-select form-select-sm">${deptOptionsHtml(false)}</select></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Machine Working On / Clerical Work</label><select id="aoWorkItem" class="form-select form-select-sm">${workSelectOptionsHtml('Folding Line 1')}</select></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">Designation</label><select id="aoDesig" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-md-3"><label class="form-label small fw-semibold">DOB</label><input id="aoDob" class="form-control form-control-sm" placeholder="01/01/1994"></div>
                <div class="col-md-2"><label class="form-label small fw-semibold">Age</label><input type="number" id="aoAge" class="form-control form-control-sm" value="30"></div>
                <div class="col-md-3"><label class="form-label small fw-semibold">Gender</label><select id="aoGender" class="form-select form-select-sm"><option value="">Auto</option><option>Male</option><option>Female</option><option>Other</option></select></div>
                <div class="col-md-4"><label class="form-label small fw-semibold">S/O / Father Name</label><input id="aoFather" class="form-control form-control-sm" placeholder="S/O: Sukdev Chaudhari"></div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-12"><label class="form-label small fw-semibold">Aadhaar Address</label><input id="aoAddress" class="form-control form-control-sm" placeholder="Village, Post, District, PIN"></div>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('aadhaarOnboardModal')">Cancel</button>
              <button type="button" id="btnSaveAadhaarEmp" class="btn btn-sm btn-primary">Verify Aadhaar &amp; Save Employee</button>
            </div>
          </div></div>
        </div>
        <div class="modal fade" id="aadhaarViewModal" tabindex="-1">
          <div class="modal-dialog modal-lg"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">Verified Aadhaar Card Record</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('aadhaarViewModal')"></button></div>
            <div class="modal-body" id="aadhaarViewBody"></div>
            <div class="modal-footer"><button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('aadhaarViewModal')">Close</button></div>
          </div></div>
        </div>`;

      function bindEmpRowBtns() {
        root.querySelectorAll('.upload-aadhaar-btn').forEach(b => {
          b.onclick = () => openOnboardModal(roster.find(x => x.code === b.dataset.code));
        });
        root.querySelectorAll('.view-aadhaar-btn').forEach(b => {
          b.onclick = () => {
            const emp = roster.find(x => x.code === b.dataset.code);
            if (!emp) return;
            const body = root.querySelector('#aadhaarViewBody');
            body.innerHTML = `
              <div class="p-3 rounded border bg-light mb-3 small">
                <div><strong>Employee ID (Full 12-Digit Aadhaar):</strong> <span class="badge bg-primary font-monospace">${esc(emp.code)}</span></div>
                <div class="mt-1"><strong>Name:</strong> ${esc(emp.employee)} &bull; <strong>Department:</strong> ${esc(emp.dept)}</div>
                ${emp.dob || emp.gender ? `<div class="mt-1"><strong>DOB / Gender:</strong> ${esc(emp.dob || '-')} ${emp.gender ? '(' + esc(emp.gender) + ')' : ''} &bull; <strong>Age:</strong> ${emp.age || 30}</div>` : ''}
                ${emp.fatherName || emp.address ? `<div class="mt-1"><strong>Guardian &amp; Address:</strong> ${esc(emp.fatherName || '')} ${emp.address ? '— ' + esc(emp.address) : ''}</div>` : ''}
                <div class="mt-1"><strong>Masked Aadhaar Number:</strong> <span class="font-monospace fw-bold text-success">${esc(emp.aadhaarMasked)}</span></div>
                <div class="mt-1"><strong>Uploaded Files:</strong> ${esc(emp.aadhaarFileName || 'Canonical KYC')}${emp.aadhaarBackFileName ? ' &amp; ' + esc(emp.aadhaarBackFileName) : ''}</div>
                <div class="mt-1"><strong>Verification SHA-256:</strong> <span class="font-monospace text-muted">${esc(emp.aadhaarSha256 || 'JMFU2-SEED')}</span></div>
              </div>
              <div class="row g-3">
                ${emp.aadhaarDataUrl && emp.aadhaarFileType && emp.aadhaarFileType.startsWith('image/')
                  ? `<div class="col-md-6 text-center"><div class="small fw-bold mb-1">Aadhaar Front</div><img src="${emp.aadhaarDataUrl}" class="img-fluid rounded border shadow-sm" style="max-height:280px;" alt="Aadhaar Front"></div>` : ''}
                ${emp.aadhaarBackDataUrl && emp.aadhaarBackFileType && emp.aadhaarBackFileType.startsWith('image/')
                  ? `<div class="col-md-6 text-center"><div class="small fw-bold mb-1">Aadhaar Back</div><img src="${emp.aadhaarBackDataUrl}" class="img-fluid rounded border shadow-sm" style="max-height:280px;" alt="Aadhaar Back"></div>` : ''}
                ${!emp.aadhaarDataUrl && !emp.aadhaarBackDataUrl
                  ? `<div class="col-12"><div class="alert alert-secondary small mb-0">Verified KYC Profile stored safely (${esc(emp.aadhaarFileName || 'Canonical ID')}). Re-upload Front/Back images via Update Aadhaar to preview photos locally in this browser.</div></div>` : ''}
              </div>`;
            openModal('aadhaarViewModal');
          };
        });
      }

      root.querySelector('#empDirDept').value = deptFilter;
      root.querySelector('#empDirDept').onchange = e => { deptFilter = e.target.value; render(); };
      root.querySelector('#empDirSearch').oninput = debounce(e => {
        searchQ = e.target.value.trim().toLowerCase();
        const tb = root.querySelector('#empDirTbody');
        if (tb) {
          tb.innerHTML = empRowsHtml(getFiltered());
          bindEmpRowBtns();
        }
      }, 120);
      root.querySelector('#btnEmpBulkExport').onclick = () => downloadFile('JMFU2_Employees_Roster.csv', AlgoriseAttendance.exportEmployeesCsv());
      root.querySelector('#btnEmpBulkImport').onclick = () => openModal('empBulkImportModal');
      root.querySelector('#empBulkCsvFile').onchange = e => {
        const f = e.target.files && e.target.files[0];
        if (!f) return;
        const r = new FileReader();
        r.onload = ev => { root.querySelector('#empBulkCsvText').value = ev.target.result || ''; };
        r.readAsText(f);
      };
      root.querySelector('#btnRunEmpBulkImport').onclick = () => {
        const txt = root.querySelector('#empBulkCsvText').value;
        const res = AlgoriseAttendance.bulkImportEmployeesCsv(txt);
        if (res && res.error) { toast(res.message, 'danger'); return; }
        closeModal('empBulkImportModal');
        toast(`Imported ${res.added} new, updated ${res.updated} (Total: ${res.total})`, 'success');
        render();
      };

      function openOnboardModal(existingEmp) {
        uploadState = { existingCode: existingEmp ? existingEmp.code : '' };
        root.querySelector('#aadhModalTitle').textContent = existingEmp
          ? `Upload Aadhaar Card for ${existingEmp.employee}`
          : 'Onboard Employee via Aadhaar Card (Front & Back OCR + Full 12-Digit ID)';
        root.querySelector('#aoName').value = existingEmp ? existingEmp.employee : '';
        root.querySelector('#aoDept').value = existingEmp ? existingEmp.dept : 'FOLDING';
        const aoBasisEl = root.querySelector('#aoSalaryBasis');
        if (aoBasisEl) aoBasisEl.value = existingEmp && existingEmp.salaryBasis ? existingEmp.salaryBasis : 'Per Month';
        root.querySelector('#aoBasic').value = existingEmp ? (existingEmp.salaryRate || existingEmp.basic) : 13500;
        root.querySelector('#aoDob').value = existingEmp ? (existingEmp.dob || '') : '';
        root.querySelector('#aoAge').value = existingEmp ? (existingEmp.age || 30) : 30;
        root.querySelector('#aoGender').value = existingEmp ? (existingEmp.gender || '') : '';
        root.querySelector('#aoFather').value = existingEmp ? (existingEmp.fatherName || '') : '';
        root.querySelector('#aoAddress').value = existingEmp ? (existingEmp.address || '') : '';
        root.querySelector('#aoDesig').value = existingEmp ? existingEmp.designation : 'Machine Operator';
        const aoWorkEl = root.querySelector('#aoWorkItem');
        if (aoWorkEl) {
          aoWorkEl.value = existingEmp && existingEmp.machineOrWork ? existingEmp.machineOrWork : 'Folding Line 1';
        }
        const aoPhotoBox = root.querySelector('#aoPhotoPreviewBox');
        if (aoPhotoBox) {
          aoPhotoBox.innerHTML = existingEmp && existingEmp.photoDataUrl
            ? `<img src="${existingEmp.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="Photo">`
            : '<span class="small text-muted fw-bold" style="font-size:10px;">Photo</span>';
        }
        uploadState.photoDataUrl = existingEmp ? (existingEmp.photoDataUrl || '') : '';
        uploadState.manualCameraPhoto = false;
        bindPhotoUploadInput(root.querySelector('#aoPhotoFile'), aoPhotoBox, uploadState, root.querySelector('#btnAoRemovePhoto'));
        root.querySelector('#aoAadhaarNum').value = '';
        root.querySelector('#aoEmpCode').value = '';
        root.querySelector('#aoOcrStatus').innerHTML = '';
        root.querySelector('#aoFilePreview').innerHTML = '';
        bindAadhaarUploader({
          root, fileId: 'aoAadhaarFile', backFileId: 'aoAadhaarBackFile',
          numId: 'aoAadhaarNum', codeId: 'aoEmpCode', nameId: 'aoName',
          dobId: 'aoDob', ageId: 'aoAge', genderId: 'aoGender',
          fatherId: 'aoFather', addressId: 'aoAddress',
          photoPreviewId: 'aoPhotoPreviewBox',
          previewId: 'aoFilePreview', statusId: 'aoOcrStatus', state: uploadState
        });
        openModal('aadhaarOnboardModal');
      }

      root.querySelector('#btnNewEmpModal').onclick = () => openOnboardModal(null);
      bindEmpRowBtns();

      root.querySelector('#btnSaveAadhaarEmp').onclick = () => {
        const aoFullName = root.querySelector('#aoName').value.trim();
        const aoFatherVal = root.querySelector('#aoFather').value || uploadState.fatherName || '';
        const aoParts = (typeof AlgoriseAadhaarOCR !== 'undefined')
          ? AlgoriseAadhaarOCR.splitIndianName(aoFullName, aoFatherVal)
          : { firstName: aoFullName, middleName: '', lastName: '' };
        const aoWorkEl = root.querySelector('#aoWorkItem');
        const aoSelOpt = aoWorkEl ? aoWorkEl.options[aoWorkEl.selectedIndex] : null;
        const aoWorkType = (aoSelOpt && aoSelOpt.dataset.wt) || (aoWorkEl && aoWorkEl.value.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
        const res = AlgoriseAttendance.upsertEmployeeWithAadhaar({
          existingCode: uploadState.existingCode,
          aadhaarNumber: root.querySelector('#aoAadhaarNum').value,
          fileName: uploadState.fileName,
          fileType: uploadState.fileType,
          fileDataUrl: uploadState.fileDataUrl,
          backFileName: uploadState.backFileName,
          backFileType: uploadState.backFileType,
          backFileDataUrl: uploadState.backFileDataUrl,
          photoDataUrl: uploadState.photoDataUrl || '',
          firstName: aoParts.firstName,
          middleName: aoParts.middleName,
          lastName: aoParts.lastName,
          employee: aoFullName,
          dept: root.querySelector('#aoDept').value,
          designation: root.querySelector('#aoDesig').value,
          workType: aoWorkType,
          machineOrWork: aoWorkEl ? aoWorkEl.value : 'Folding Line 1',
          salaryBasis: root.querySelector('#aoSalaryBasis') ? root.querySelector('#aoSalaryBasis').value : 'Per Month',
          salaryRate: Number(root.querySelector('#aoBasic').value || 13500),
          basic: Number(root.querySelector('#aoBasic').value || 13500),
          dob: root.querySelector('#aoDob').value || uploadState.dob || '',
          age: Number(root.querySelector('#aoAge').value || uploadState.age || 30),
          gender: root.querySelector('#aoGender').value || uploadState.gender || '',
          fatherName: aoFatherVal,
          address: root.querySelector('#aoAddress').value || uploadState.address || ''
        });
        if (res.error) {
          toast(res.message, 'danger');
          return;
        }
        closeModal('aadhaarOnboardModal');
        toast(`Saved ${res.employee} with Employee ID = ${res.code} (Full Aadhaar Verified)!`, 'success');
        render();
      };
    }
    render();
  }

  // 22. employee-create.html - Dedicated Aadhaar KYC Onboarding Form
  function mountEmployeeCreatePage(root) {
    const state = {};
    root.innerHTML = `
      ${breadcrumbHtml('Employee Onboarding & Mandatory Aadhaar Verification')}
      <div class="card border-0 shadow-sm" style="border-radius:12px;">
        <div class="card-body">
          <div class="alert alert-primary small mb-3">
            <strong>UIDAI Auto-OCR Onboarding (5,000+ Scale):</strong> Upload Front &amp; Back of the Aadhaar Card to automatically extract Name, DOB, Age, Address &amp; <strong>Full 12-Digit Aadhaar Employee ID</strong>.
          </div>
          <form id="empCreateForm" class="row g-3">
            <div class="col-12">
              <div class="p-3 rounded border bg-light row g-3 align-items-center">
                <div class="col-auto text-center">
                  <div id="ecPhotoPreviewBox" style="width:74px;height:74px;border-radius:12px;background:#e2e8f0;display:flex;align-items:center;justify-content:center;overflow:hidden;border:2px solid #cbd5e1;">
                    <span class="small text-muted fw-bold">Photo</span>
                  </div>
                  <div class="d-flex flex-column gap-1 mt-1">
                    <label class="btn btn-xs btn-primary mb-0 py-1 px-2" style="cursor:pointer;font-size:11px;">
                      Upload Photo
                      <input type="file" id="ecPhotoFile" accept="image/*" class="d-none">
                    </label>
                    <button type="button" id="btnEcRemovePhoto" class="btn btn-xs btn-outline-danger py-0 px-1" style="font-size:10px;display:none;">Remove</button>
                  </div>
                </div>
                <div class="col">
                  <div class="row g-2">
                    <div class="col-md-6"><label class="form-label small fw-semibold">1. Upload Aadhaar FRONT (Photo, Name, DOB) *</label><input type="file" id="ecAadhaarFile" accept="image/*,.pdf" required class="form-control form-control-sm"></div>
                    <div class="col-md-6"><label class="form-label small fw-semibold">2. Upload Aadhaar BACK (Address, S/O)</label><input type="file" id="ecAadhaarBackFile" accept="image/*,.pdf" class="form-control form-control-sm"></div>
                    <div class="col-12" id="ecOcrStatus"></div>
                    <div class="col-12" id="ecFilePreview"></div>
                  </div>
                </div>
              </div>
            </div>
            <div class="col-md-6"><label class="form-label small fw-semibold">12-Digit Aadhaar Number *</label><input id="ecAadhaarNum" maxlength="14" required class="form-control form-control-sm font-monospace" placeholder="8573 7919 0767"></div>
            <div class="col-md-6"><label class="form-label small fw-semibold">Employee ID (Full 12-Digit Aadhaar)</label><input id="ecEmpCode" readonly required class="form-control form-control-sm font-monospace bg-light" placeholder="Auto 12-Digit Aadhaar"></div>
            <div class="col-md-6"><label class="form-label small fw-semibold">Full Name *</label><input id="ecName" required class="form-control form-control-sm" placeholder="Auto-filled via OCR or type"></div>
            <div class="col-md-3"><label class="form-label small fw-semibold">Salary Per (Master)</label><select id="ecSalaryBasis" class="form-select form-select-sm"><option value="Per Month">Per Month</option><option value="Per Day">Per Day</option><option value="Per Hour">Per Hour</option></select></div>
            <div class="col-md-3"><label class="form-label small fw-semibold">Salary Rate (₹)</label><input type="number" id="ecBasic" required min="50" class="form-control form-control-sm" value="13500"></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Department</label><select id="ecDept" class="form-select form-select-sm">${deptOptionsHtml(false)}</select></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Machine Working On / Clerical Work</label><select id="ecWorkItem" class="form-select form-select-sm">${workSelectOptionsHtml('Folding Line 1')}</select></div>
            <div class="col-md-4"><label class="form-label small fw-semibold">Designation</label><select id="ecDesig" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select></div>
            <div class="col-md-3"><label class="form-label small fw-semibold">DOB</label><input id="ecDob" class="form-control form-control-sm" placeholder="01/01/1994"></div>
            <div class="col-md-3"><label class="form-label small fw-semibold">Age (Years)</label><input type="number" id="ecAge" required min="18" max="75" class="form-control form-control-sm" value="30"></div>
            <div class="col-md-3"><label class="form-label small fw-semibold">Gender</label><select id="ecGender" class="form-select form-select-sm"><option value="">Auto</option><option>Male</option><option>Female</option><option>Other</option></select></div>
            <div class="col-md-3"><label class="form-label small fw-semibold">Father / Guardian (S/O)</label><input id="ecFather" class="form-control form-control-sm" placeholder="S/O: Sukdev Chaudhari"></div>
            <div class="col-12"><label class="form-label small fw-semibold">Address</label><input id="ecAddress" class="form-control form-control-sm" placeholder="Nagwan, Gaya, Bihar - 824210"></div>
            <div class="col-12 d-flex gap-2 pt-2">
              <button type="submit" class="btn btn-primary btn-sm px-4">Verify Aadhaar &amp; Onboard Employee</button>
              <a href="employees.html" class="btn btn-outline-secondary btn-sm">View Employee Directory</a>
            </div>
          </form>
        </div>
      </div>`;

    bindPhotoUploadInput(root.querySelector('#ecPhotoFile'), root.querySelector('#ecPhotoPreviewBox'), state, root.querySelector('#btnEcRemovePhoto'));
    bindAadhaarUploader({
      root, fileId: 'ecAadhaarFile', backFileId: 'ecAadhaarBackFile',
      numId: 'ecAadhaarNum', codeId: 'ecEmpCode', nameId: 'ecName',
      dobId: 'ecDob', ageId: 'ecAge', genderId: 'ecGender',
      fatherId: 'ecFather', addressId: 'ecAddress',
      photoPreviewId: 'ecPhotoPreviewBox',
      previewId: 'ecFilePreview', statusId: 'ecOcrStatus', state
    });

    root.querySelector('#empCreateForm').onsubmit = function(e) {
      e.preventDefault();
      const ecFullName = root.querySelector('#ecName').value.trim();
      const ecFatherVal = root.querySelector('#ecFather').value || state.fatherName || '';
      const ecParts = (typeof AlgoriseAadhaarOCR !== 'undefined')
        ? AlgoriseAadhaarOCR.splitIndianName(ecFullName, ecFatherVal)
        : { firstName: ecFullName, middleName: '', lastName: '' };
      const ecWorkEl = root.querySelector('#ecWorkItem');
      const ecSelOpt = ecWorkEl ? ecWorkEl.options[ecWorkEl.selectedIndex] : null;
      const ecWorkType = (ecSelOpt && ecSelOpt.dataset.wt) || (ecWorkEl && ecWorkEl.value.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
      const res = AlgoriseAttendance.upsertEmployeeWithAadhaar({
        aadhaarNumber: root.querySelector('#ecAadhaarNum').value,
        fileName: state.fileName,
        fileType: state.fileType,
        fileDataUrl: state.fileDataUrl,
        backFileName: state.backFileName,
        backFileType: state.backFileType,
        backFileDataUrl: state.backFileDataUrl,
        photoDataUrl: state.photoDataUrl || '',
        firstName: ecParts.firstName,
        middleName: ecParts.middleName,
        lastName: ecParts.lastName,
        employee: ecFullName,
        dept: root.querySelector('#ecDept').value,
        designation: root.querySelector('#ecDesig').value,
        workType: ecWorkType,
        machineOrWork: ecWorkEl ? ecWorkEl.value : 'Folding Line 1',
        salaryBasis: root.querySelector('#ecSalaryBasis') ? root.querySelector('#ecSalaryBasis').value : 'Per Month',
        salaryRate: Number(root.querySelector('#ecBasic').value || 13500),
        basic: Number(root.querySelector('#ecBasic').value || 13500),
        age: Number(root.querySelector('#ecAge').value || 30),
        dob: root.querySelector('#ecDob').value || state.dob || '',
        gender: root.querySelector('#ecGender').value || state.gender || '',
        fatherName: ecFatherVal,
        address: root.querySelector('#ecAddress').value || state.address || ''
      });
      if (res.error) {
        toast(res.message, 'danger');
        return;
      }
      toast(`Onboarded ${res.employee} with Employee ID ${res.code} (Full Aadhaar Verified)!`, 'success');
      setTimeout(() => { window.location.href = 'employees.html'; }, 900);
    };
  }

  // 23. canteen.html - Dedicated Canteen Token Counter & Mess Billing
  function mountCanteenPage(root) {
    function render() {
      const logs = AlgoriseAttendance.getCanteenLogs();
      const today = new Date().toISOString().slice(0, 10);
      const todayMeals = logs.filter(l => l.date === today).reduce((s, l) => s + Number(l.qty || 1), 0);
      const totalAmt = logs.reduce((s, l) => s + Number(l.total || 0), 0);

      root.innerHTML = `
        ${breadcrumbHtml('Factory Canteen Counter & Mess Coupon Ledger')}
        ${kpiRowHtml([
          { label: 'Meals / Tokens Today', value: todayMeals, color: '#0f766e', sub: 'Chai, Snacks & Thali' },
          { label: 'Total Canteen Billing', value: fmtInr(totalAmt), color: '#d97706', sub: 'Auto-synced to Employee Card' },
          { label: 'Active Meal Counters', value: '2 Active', color: '#2563eb', sub: 'Main Gate + Night Dyeing Mess' },
          { label: 'Enrolled Staff', value: AlgoriseAttendance.getRoster().length + ' (Unit: 493)', color: '#15803d', sub: 'Click Emp Code for Card' }
        ])}
        <div class="card border-0 shadow-sm mb-4" style="border-radius:12px;">
          <div class="card-body">
            <h6 class="fw-bold mb-2">Issue Canteen Meal / Chai Token</h6>
            <div class="row g-2 align-items-end">
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Operator (Search / Select ID)</label>
                <select id="cntEmpSel" class="form-select form-select-sm">${empOptionsHtml()}</select>
              </div>
              <div class="col-md-4"><label class="form-label small fw-semibold mb-1">Menu Item</label>
                <select id="cntMenuSel" class="form-select form-select-sm">
                  <option value="Standard Lunch Thali|55">Standard Lunch Thali (₹55)</option>
                  <option value="Night Shift Dinner Thali|55">Night Shift Dinner Thali (₹55)</option>
                  <option value="Morning Chai & Snacks|15">Morning Chai &amp; Snacks (₹15)</option>
                  <option value="Tea / Coffee Cup|10">Tea / Coffee Cup (₹10)</option>
                  <option value="Special Tiffin Combo|75">Special Tiffin Combo (₹75)</option>
                </select>
              </div>
              <div class="col-md-1"><label class="form-label small fw-semibold mb-1">Qty</label><input type="number" id="cntQtyIn" min="1" value="1" class="form-control form-control-sm"></div>
              <div class="col-md-3 d-flex gap-2">
                <button type="button" id="btnIssueCanteen" class="btn btn-sm btn-primary flex-grow-1">Issue Meal Token</button>
                <button type="button" id="btnCsvCanteen" class="btn btn-sm btn-outline-success">CSV</button>
              </div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr><th>Token ID</th><th>Emp Code</th><th>Employee Name</th><th>Department</th><th>Item</th><th>Qty</th><th>Total Charge</th><th>Date &amp; Time</th><th>Counter</th></tr>
              </thead>
              <tbody>
                ${logs.map(l => `
                  <tr>
                    <td class="fw-bold text-primary small">${esc(l.id)}</td>
                    <td><span class="algorise-emp-code-pill" data-emp-code="${esc(l.empCode)}">${esc(l.empCode)}</span></td>
                    <td class="fw-semibold">${esc(l.employee)}</td>
                    <td class="small">${esc(l.dept)}</td>
                    <td class="small fw-semibold">${esc(l.item)}</td>
                    <td>${l.qty}</td>
                    <td class="fw-bold text-danger">${fmtInr(l.total)}</td>
                    <td class="small">${esc(l.date)} ${esc(l.time)}</td>
                    <td class="small text-muted">${esc(l.issuedBy)}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;

      root.querySelector('#btnIssueCanteen').onclick = () => {
        const empCode = root.querySelector('#cntEmpSel').value;
        const [item, price] = root.querySelector('#cntMenuSel').value.split('|');
        const qty = Number(root.querySelector('#cntQtyIn').value || 1);
        const res = AlgoriseAttendance.issueCanteenToken({ empCode, item, unitPrice: Number(price), qty });
        toast(`Issued ${res.item} x${res.qty} (${fmtInr(res.total)}) to ${res.employee} [${res.empCode}]`, 'success');
        render();
      };
      root.querySelector('#btnCsvCanteen').onclick = () => downloadFile('Canteen_Meal_Ledger_JMFU2.csv', AlgoriseAttendance.generateCanteenCsv());
    }
    render();
  }

  // 24. supervisor.html - Mobile-First Supervisor Phone View (2-Click Photo + Aadhaar Onboarding & Attendance Only)
  function mountSupervisorPhoneView(root) {
    let activeTab = 'onboard'; // 'onboard' | 'attendance'
    let searchQ = '';
    let deptFilter = 'ALL';
    let supAttDate = new Date().toISOString().slice(0, 10);
    let supShiftFilter = 'ALL';
    let camStream = null;
    const formState = { existingCode: '' };

    function stopCam() {
      if (camStream) {
        try { camStream.getTracks().forEach(t => t.stop()); } catch(e) {}
        camStream = null;
      }
    }

    function compressPhotoFile(file, cb) {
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

    function render() {
      if (typeof window !== 'undefined') window._algPageRerender = render;
      const roster = AlgoriseAttendance.getRoster();
      const today = supAttDate || new Date().toISOString().slice(0, 10);
      const rosterMapSup = {};
      roster.forEach(e => { rosterMapSup[e.code] = e; });
      const muster = AlgoriseAttendance.getDailyMuster(today);
      const presentCnt = muster.filter(m => m.status === 'Present').length;
      const filteredMuster = muster.filter(m =>
        (deptFilter === 'ALL' || m.dept === deptFilter) &&
        (!searchQ || m.employee.toLowerCase().includes(searchQ) || m.code.toLowerCase().includes(searchQ))
      );
      const supPunches = AlgoriseAttendance.getPunches().filter(p =>
        (p.date || today) === today &&
        (supShiftFilter === 'ALL' || (p.shift || '') === supShiftFilter) &&
        (deptFilter === 'ALL' || (p.dept || '') === deptFilter) &&
        (!searchQ || (p.employee || '').toLowerCase().includes(searchQ) || (p.code || '').toLowerCase().includes(searchQ))
      );

      root.innerHTML = `
        <style>
          @media (max-width: 767px) {
            body, .main-wrapper, .page-wrapper, .page-content { max-width: 100vw !important; overflow-x: hidden !important; }
            .page-wrapper { margin-left: 0 !important; width: 100% !important; }
            .page-content { padding: 70px 12px 92px 12px !important; }
            #hm-ai-fab { display: none !important; }
          }
          .sup-phone-shell select.form-select { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        </style>
        <div class="sup-phone-shell" style="max-width:740px;margin:0 auto;">
          <!-- Phone App Header -->
          <div class="card border-0 shadow-sm mb-3 text-white" style="border-radius:14px;background:linear-gradient(135deg,#0f766e 0%,#115e59 100%);">
            <div class="card-body p-3">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                <div>
                  <div class="badge bg-warning text-dark mb-1" style="font-size:10px;font-weight:800;">SUPERVISOR PHONE CONSOLE &bull; ATTENDANCE ONLY</div>
                  <h5 class="fw-bold mb-0">2-Click Employee Onboarding &amp; Attendance</h5>
                </div>
                <div class="text-end small">
                  <div class="fw-bold">${presentCnt} / ${muster.length} Present Today</div>
                  <div style="opacity:.85;font-size:11px;">Unit JMFU2 &bull; ${today}</div>
                </div>
              </div>
              <!-- Allowed Attendance Shortcuts Only -->
              <div class="d-flex gap-1 flex-wrap mt-2 pt-2" style="border-top:1px solid rgba(255,255,255,0.2);">
                <a href="attendance.html" class="btn btn-xs btn-sm btn-light fw-semibold" style="font-size:11px;">Daily Muster</a>
                <a href="attendance-logs.html" class="btn btn-xs btn-sm btn-light fw-semibold" style="font-size:11px;">Punch Logs</a>
                <a href="qr.html" class="btn btn-xs btn-sm btn-light fw-semibold" style="font-size:11px;">QR Gate</a>
                <a href="nfc.html" class="btn btn-xs btn-sm btn-light fw-semibold" style="font-size:11px;">NFC Tap</a>
                <a href="monthly-report.html" class="btn btn-xs btn-sm btn-light fw-semibold" style="font-size:11px;">Monthly Grid</a>
              </div>
            </div>
          </div>

          <!-- Switch Tabs: 2-Click Onboard vs Quick Mobile Attendance -->
          <div class="d-flex gap-2 mb-3">
            <button type="button" id="supTabOnboardBtn" class="btn flex-grow-1 fw-bold py-2 ${activeTab === 'onboard' ? 'btn-primary' : 'btn-outline-primary'}" style="border-radius:10px;">
              1. Photo + Aadhaar Onboard
            </button>
            <button type="button" id="supTabAttBtn" class="btn flex-grow-1 fw-bold py-2 ${activeTab === 'attendance' ? 'btn-success' : 'btn-outline-success'}" style="border-radius:10px;">
              2. Phone Attendance (${presentCnt}/${muster.length})
            </button>
          </div>

          <!-- TAB 1: FORM 1 (LOAD EXISTING OR ONBOARD NEW: PHOTO + AADHAAR OCR -> SAVE) -->
          <div id="supPaneOnboard" style="display:${activeTab === 'onboard' ? 'block' : 'none'};">
            <div class="card border-0 shadow-sm mb-3" style="border-radius:14px;">
              <div class="card-body p-3">
                <div class="p-2 rounded border mb-3 bg-light">
                  <div class="small fw-bold mb-1">Load Existing Employee to Update Aadhaar &amp; Details (Optional)</div>
                  <div class="row g-2 align-items-start">
                    <div class="col-12 col-sm-8">
                      ${empPickerHtml('supLoadEmpSel', 'Search Last 4 ID digits or Name...')}
                    </div>
                    <div class="col-12 col-sm-4 d-flex gap-2">
                      <button type="button" id="btnSupLoadEmp" class="btn btn-sm btn-outline-primary fw-bold flex-grow-1">Load</button>
                      <button type="button" id="btnSupResetEmp" class="btn btn-sm btn-outline-secondary">New</button>
                    </div>
                  </div>
                  <div id="supEditBanner" class="mt-2"></div>
                </div>
                <form id="supPhoneOnboardForm" class="space-y-3">
                  <!-- CLICK 1: EMPLOYEE LIVE PHOTO -->
                  <div class="p-3 rounded border mb-3" style="background:#f8fafc;">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                      <span class="badge bg-primary">STEP 1 / CLICK 1</span>
                      <span class="small fw-bold text-dark">Capture Employee Photo</span>
                    </div>
                    <div class="d-flex align-items-center gap-3 flex-wrap">
                      <div id="supPhotoPreviewBox" style="width:76px;height:76px;border-radius:12px;background:#e2e8f0;display:flex;align-items:center;justify-content:center;overflow:hidden;border:2px solid #cbd5e1;flex-shrink:0;">
                        <span class="small text-muted fw-bold">No Photo</span>
                      </div>
                      <div class="flex-grow-1">
                        <div class="d-flex gap-2 flex-wrap mb-2">
                          <button type="button" id="btnSupOpenCam" class="btn btn-sm btn-outline-primary fw-bold">Open Camera</button>
                          <label class="btn btn-sm btn-primary fw-bold mb-0" style="cursor:pointer;">
                            Snap / Upload Photo
                            <input type="file" id="supEmpPhotoIn" accept="image/*" class="d-none">
                          </label>
                          <button type="button" id="btnSupRemovePhoto" class="btn btn-sm btn-outline-danger fw-bold" style="display:none;">Remove</button>
                        </div>
                        <div class="text-muted" style="font-size:11px;">Captures worker selfie or gallery portrait for ID badge &amp; History Card.</div>
                      </div>
                    </div>
                    <div id="supCamBox" class="mt-2 d-none text-center">
                      <video id="supCamVid" autoplay playsinline muted style="width:100%;max-height:220px;border-radius:10px;background:#000;"></video>
                      <button type="button" id="btnSupSnapCam" class="btn btn-sm btn-success fw-bold mt-2 w-100">Capture Portrait Now</button>
                    </div>
                  </div>

                  <!-- CLICK 2: AADHAAR CARD SCAN -->
                  <div class="p-3 rounded border mb-3" style="background:#f0fdfa;border-color:#99f6e4 !important;">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                      <span class="badge bg-success">STEP 2 / CLICK 2</span>
                      <span class="small fw-bold text-dark">Snap / Upload Aadhaar Card (Auto-Fills Details)</span>
                    </div>
                    <div class="row g-2">
                      <div class="col-12 col-sm-6">
                        <label class="form-label small fw-bold mb-1">Aadhaar FRONT (Required) *</label>
                        <input type="file" id="supAadhaarFrontIn" accept="image/*,.pdf" capture="environment" class="form-control form-control-sm">
                      </div>
                      <div class="col-12 col-sm-6">
                        <label class="form-label small fw-bold mb-1">Aadhaar BACK (Address / S/O)</label>
                        <input type="file" id="supAadhaarBackIn" accept="image/*,.pdf" capture="environment" class="form-control form-control-sm">
                      </div>
                      <div class="col-12 mt-2" id="supOcrStatus"></div>
                      <div class="col-12 mt-1" id="supFilePreview"></div>
                    </div>
                  </div>

                  <!-- AUTO-POPULATED FIELDS -->
                  <div class="row g-2 mb-3">
                    <div class="col-12 col-sm-6">
                      <label class="form-label small fw-bold mb-1">12-Digit Aadhaar Number *</label>
                      <input id="supAadhaarNum" maxlength="14" required class="form-control form-control-sm font-monospace" placeholder="8573 7919 0767">
                    </div>
                    <div class="col-12 col-sm-6">
                      <label class="form-label small fw-bold mb-1">Employee ID (Full 12-Digit Aadhaar)</label>
                      <input id="supEmpCode" readonly required class="form-control form-control-sm font-monospace bg-light" placeholder="Auto 12-Digit Aadhaar ID">
                    </div>
                    <div class="col-12 col-sm-4">
                      <label class="form-label small fw-bold mb-1">First Name *</label>
                      <input id="supFirstName" required class="form-control form-control-sm" placeholder="First">
                    </div>
                    <div class="col-12 col-sm-4">
                      <label class="form-label small fw-bold mb-1">Middle Name</label>
                      <input id="supMiddleName" class="form-control form-control-sm" placeholder="Middle Name">
                    </div>
                    <div class="col-12 col-sm-4">
                      <label class="form-label small fw-bold mb-1">Last Name</label>
                      <input id="supLastName" class="form-control form-control-sm" placeholder="Surname">
                    </div>
                    <div class="col-6 col-sm-5">
                      <label class="form-label small fw-bold mb-1">Date of Birth</label>
                      <input id="supDob" class="form-control form-control-sm" placeholder="01/01/1994">
                    </div>
                    <div class="col-3 col-sm-3">
                      <label class="form-label small fw-bold mb-1">Age</label>
                      <input type="number" id="supAge" class="form-control form-control-sm" value="30">
                    </div>
                    <div class="col-3 col-sm-4">
                      <label class="form-label small fw-bold mb-1">Gender</label>
                      <select id="supGender" class="form-select form-select-sm"><option value="">Auto</option><option>Male</option><option>Female</option><option>Other</option></select>
                    </div>
                    <div class="col-12 col-sm-6">
                      <label class="form-label small fw-bold mb-1">Father / Guardian (S/O)</label>
                      <input id="supFather" class="form-control form-control-sm" placeholder="S/O Name">
                    </div>
                    <div class="col-12 col-sm-4">
                      <label class="form-label small fw-bold mb-1">Department</label>
                      <select id="supDept" class="form-select form-select-sm">${deptOptionsHtml(false)}</select>
                    </div>
                    <div class="col-12 col-sm-4">
                      <label class="form-label small fw-bold mb-1">Machine / Clerical Work</label>
                      <select id="supWorkItem" class="form-select form-select-sm">${workSelectOptionsHtml('Folding Line 1')}</select>
                    </div>
                    <div class="col-12 col-sm-4">
                      <label class="form-label small fw-bold mb-1">Designation</label>
                      <select id="supDesig" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select>
                    </div>
                    <div class="col-12">
                      <label class="form-label small fw-bold mb-1">Address (From Aadhaar Back)</label>
                      <input id="supAddress" class="form-control form-control-sm" placeholder="Village, Post, City, PIN">
                    </div>
                  </div>

                  <div class="form-check form-switch mb-3">
                    <input class="form-check-input" type="checkbox" id="supMarkPresentNow" checked>
                    <label class="form-check-label small fw-semibold" for="supMarkPresentNow">Also mark Employee <strong>Present Today</strong> immediately on save</label>
                  </div>

                  <button type="submit" id="btnSupSaveEmp" class="btn btn-success w-100 fw-bold py-2" style="font-size:15px;border-radius:10px;">
                    Save Employee ID &amp; Verified Attendance Profile
                  </button>
                </form>
              </div>
            </div>
          </div>

          <!-- TAB 2: MOBILE ATTENDANCE, MANUAL PUNCHING (DATE, SHIFT, EDIT, DELETE, HISTORY) -->
          <div id="supPaneAtt" style="display:${activeTab === 'attendance' ? 'block' : 'none'};">
            <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;border-left:4px solid #2563eb !important;">
              <div class="card-body p-3">
                <div class="small fw-bold text-primary mb-2">Quick Manual Punch (Date, Shift, Dept, Machine, Designation &amp; Hours)</div>
                <div class="mb-2">
                  ${empPickerHtml('supManEmpSel', 'Search Emp Code / Last 4 or Name...', true, { dept: 'supManDeptSel', desig: 'supManDesigSel', wt: 'supManWtSel', machine: 'supManMachSel', shift: 'supManShiftSel' })}
                </div>
                <div class="row g-2">
                  <div class="col-6 col-sm-4"><label class="form-label small fw-semibold mb-0">Date</label><input type="date" id="supManDateIn" class="form-control form-control-sm" value="${esc(today)}"></div>
                  <div class="col-6 col-sm-8"><label class="form-label small fw-semibold mb-0">Shift</label><select id="supManShiftSel" class="form-select form-select-sm">${shiftOptionsHtml('Day Shift A (General Production)', false)}</select></div>
                  <div class="col-6 col-sm-4"><label class="form-label small fw-semibold mb-0">Department</label><select id="supManDeptSel" class="form-select form-select-sm">${deptOptionsHtml(false)}</select></div>
                  <div class="col-6 col-sm-4"><label class="form-label small fw-semibold mb-0">Work Type</label><select id="supManWtSel" class="form-select form-select-sm"><option value="Machine">Machine</option><option value="Clerical Work">Clerical Work</option></select></div>
                  <div class="col-6 col-sm-4"><label class="form-label small fw-semibold mb-0">Machine / Clerical</label><select id="supManMachSel" class="form-select form-select-sm">${workSelectOptionsHtml('Folding Line 1')}</select></div>
                  <div class="col-6 col-sm-4"><label class="form-label small fw-semibold mb-0">Designation / Post</label><select id="supManDesigSel" class="form-select form-select-sm">${designationOptionsHtml('Machine Operator')}</select></div>
                  <div class="col-4 col-sm-2"><label class="form-label small fw-semibold mb-0">Hours</label><input type="number" id="supManHrsIn" step="0.5" min="0.5" max="24" value="12" class="form-control form-control-sm"></div>
                  <div class="col-4 col-sm-3"><label class="form-label small fw-semibold mb-0">Type</label><select id="supManTypeSel" class="form-select form-select-sm"><option value="CHECK_IN">CHECK_IN</option><option value="CHECK_OUT">CHECK_OUT</option></select></div>
                  <div class="col-4 col-sm-3 d-flex align-items-end"><button type="button" id="btnSupManSubmit" class="btn btn-sm btn-primary fw-bold w-100">Punch Now</button></div>
                </div>
              </div>
            </div>
            <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
              <div class="card-body p-3">
                <div class="row g-2">
                  <div class="col-6 col-sm-4"><input type="date" id="supAttDate" class="form-control form-control-sm" value="${esc(today)}"></div>
                  <div class="col-6 col-sm-4"><select id="supAttShift" class="form-select form-select-sm">${shiftOptionsHtml(supShiftFilter, true)}</select></div>
                  <div class="col-12 col-sm-4"><select id="supAttDept" class="form-select form-select-sm">${deptOptionsHtml(true)}</select></div>
                  <div class="col-12"><input id="supAttSearch" class="form-control form-control-sm" placeholder="Search Emp Code, Last 4 or Name..." value="${esc(searchQ)}"></div>
                </div>
              </div>
            </div>
            ${punchedNameListCardHtml(supPunches, rosterMapSup, today, supShiftFilter)}
            <div class="d-flex flex-column gap-2 mt-2">
              ${filteredMuster.map(m => {
                const rEmp = roster.find(x => x.code === m.code) || {};
                const badgeCls = m.status === 'Present' ? 'bg-success' : m.status === 'Half Day' ? 'bg-warning text-dark' : 'bg-danger';
                return `
                  <div class="card border-0 shadow-sm alg-lazy-row" style="border-radius:12px;">
                    <div class="card-body p-3">
                      <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
                        <div class="d-flex align-items-center gap-2">
                          <div style="width:42px;height:42px;border-radius:10px;background:#e2e8f0;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:13px;overflow:hidden;flex-shrink:0;">
                            ${rEmp.photoDataUrl ? `<img src="${rEmp.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="">` : esc((m.employee || 'OP').slice(0, 2))}
                          </div>
                          <div>
                            <div class="fw-bold text-dark" style="font-size:14px;">${esc(m.employee)}</div>
                            <div class="d-flex align-items-center gap-1 flex-wrap mt-1">
                              <span class="algorise-emp-code-pill font-monospace" data-emp-code="${esc(m.code)}">${esc(m.code)}</span>
                              <span class="text-muted small">${esc(m.dept)}</span>
                            </div>
                          </div>
                        </div>
                        <span class="badge ${badgeCls}">${esc(m.status)}</span>
                      </div>
                      <div class="small text-muted mb-2">
                        In: <strong>${esc(m.inTime)}</strong> &bull; Out: <strong>${esc(m.outTime)}</strong> &bull; Worked: <strong>${Number(m.workedHours || 0).toFixed(1)}h</strong>
                      </div>
                      <div class="d-flex gap-1 flex-wrap">
                        <button type="button" class="btn btn-sm btn-success flex-grow-1 sup-att-btn" data-code="${esc(m.code)}" data-st="Present" data-ptype="CHECK_IN">Present / IN</button>
                        <button type="button" class="btn btn-sm btn-primary flex-grow-1 sup-att-btn" data-code="${esc(m.code)}" data-st="Present" data-ptype="CHECK_OUT">Check-Out</button>
                        <button type="button" class="btn btn-sm btn-warning text-dark sup-att-btn" data-code="${esc(m.code)}" data-st="Half Day">Half</button>
                        <button type="button" class="btn btn-sm btn-outline-danger sup-att-btn" data-code="${esc(m.code)}" data-st="Absent">Absent</button>
                        <button type="button" class="btn btn-sm btn-outline-secondary sup-edit-btn" data-code="${esc(m.code)}">Edit ID</button>
                      </div>
                    </div>
                  </div>`;
              }).join('')}
            </div>
          </div>
        </div>`;

      root.querySelector('#supTabOnboardBtn').onclick = () => { activeTab = 'onboard'; render(); };
      root.querySelector('#supTabAttBtn').onclick = () => { stopCam(); activeTab = 'attendance'; render(); };

      // Camera photo capture
      const photoPreviewBox = root.querySelector('#supPhotoPreviewBox');
      const supRemPhotoBtn = root.querySelector('#btnSupRemovePhoto');
      const renderSupPhoto = bindPhotoUploadInput(root.querySelector('#supEmpPhotoIn'), photoPreviewBox, formState, supRemPhotoBtn);
      root.querySelector('#btnSupOpenCam').onclick = async () => {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
          toast('Camera stream unavailable here; use Snap / Upload Photo.', 'warning');
          return;
        }
        try {
          camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
          const box = root.querySelector('#supCamBox');
          const vid = root.querySelector('#supCamVid');
          box.classList.remove('d-none');
          vid.srcObject = camStream;
        } catch(err) {
          toast('Camera fallback: use Snap / Upload Photo button.', 'warning');
        }
      };
      root.querySelector('#btnSupSnapCam').onclick = () => {
        const vid = root.querySelector('#supCamVid');
        if (!vid || vid.readyState < 2) return;
        const c = document.createElement('canvas');
        c.width = 480;
        c.height = Math.round((vid.videoHeight / Math.max(1, vid.videoWidth)) * 480) || 360;
        c.getContext('2d').drawImage(vid, 0, 0, c.width, c.height);
        formState.photoDataUrl = c.toDataURL('image/jpeg', 0.8);
        formState.manualCameraPhoto = true;
        renderSupPhoto();
        root.querySelector('#supCamBox').classList.add('d-none');
        stopCam();
        toast('Portrait snapped from camera!', 'success');
      };

      // Bind Aadhaar Front + Back OCR + Photo Extraction + Auto-Update All Details
      bindAadhaarUploader({
        root,
        fileId: 'supAadhaarFrontIn',
        backFileId: 'supAadhaarBackIn',
        numId: 'supAadhaarNum',
        codeId: 'supEmpCode',
        firstNameId: 'supFirstName',
        middleNameId: 'supMiddleName',
        lastNameId: 'supLastName',
        dobId: 'supDob',
        ageId: 'supAge',
        genderId: 'supGender',
        fatherId: 'supFather',
        addressId: 'supAddress',
        photoPreviewId: 'supPhotoPreviewBox',
        previewId: 'supFilePreview',
        statusId: 'supOcrStatus',
        state: formState
      });

      function loadEmployeeIntoForm(emp) {
        if (!emp) return;
        formState.existingCode = emp.code;
        formState.photoDataUrl = emp.photoDataUrl || '';
        formState.manualCameraPhoto = false;
        formState.fileName = emp.aadhaarFileName || '';
        formState.fileType = emp.aadhaarFileType || '';
        formState.fileDataUrl = emp.aadhaarDataUrl || '';
        formState.backFileName = emp.aadhaarBackFileName || '';
        formState.backFileType = emp.aadhaarBackFileType || '';
        formState.backFileDataUrl = emp.aadhaarBackDataUrl || '';
        activeTab = 'onboard';
        render();
        const split = (typeof AlgoriseAadhaarOCR !== 'undefined')
          ? AlgoriseAadhaarOCR.splitIndianName(emp.employee, emp.fatherName)
          : { firstName: emp.employee, middleName: '', lastName: '' };
        root.querySelector('#supFirstName').value = emp.firstName || split.firstName || '';
        root.querySelector('#supMiddleName').value = emp.middleName || split.middleName || '';
        root.querySelector('#supLastName').value = emp.lastName || split.lastName || '';
        root.querySelector('#supDob').value = emp.dob || '';
        root.querySelector('#supAge').value = emp.age || 30;
        root.querySelector('#supGender').value = emp.gender || '';
        root.querySelector('#supFather').value = emp.fatherName || '';
        root.querySelector('#supAddress').value = emp.address || '';
        root.querySelector('#supDept').value = emp.dept || 'FOLDING';
        const swEl = root.querySelector('#supWorkItem');
        if (swEl && emp.machineOrWork) swEl.value = emp.machineOrWork;
        const sdEl = root.querySelector('#supDesig');
        if (sdEl && emp.designation) sdEl.value = emp.designation;
        if (/^\d{12}$/.test(emp.code || '')) {
          root.querySelector('#supAadhaarNum').value = emp.code.replace(/(\d{4})(?=\d)/g, '$1 ');
          root.querySelector('#supEmpCode').value = emp.code;
        }
        const eb = root.querySelector('#supEditBanner');
        if (eb) {
          eb.innerHTML = `<div class="badge bg-warning text-dark">Editing ${esc(emp.employee)} (${esc(emp.code)}) — upload Aadhaar to extract &amp; update all actual details</div>`;
        }
        toast(`Loaded ${emp.employee} (${emp.code}) — upload Aadhaar image to update all details.`, 'info');
      }

      const loadBtn = root.querySelector('#btnSupLoadEmp');
      if (loadBtn) {
        loadBtn.onclick = () => {
          const code = root.querySelector('#supLoadEmpSel').value;
          const emp = roster.find(x => x.code === code);
          if (!emp) { toast('Search and select a valid employee first.', 'warning'); return; }
          loadEmployeeIntoForm(emp);
        };
      }
      const resetBtn = root.querySelector('#btnSupResetEmp');
      if (resetBtn) {
        resetBtn.onclick = () => {
          Object.keys(formState).forEach(k => delete formState[k]);
          formState.existingCode = '';
          render();
        };
      }

      root.querySelector('#supPhoneOnboardForm').onsubmit = e => {
        e.preventDefault();
        const firstName = root.querySelector('#supFirstName').value.trim();
        const middleName = root.querySelector('#supMiddleName').value.trim();
        const lastName = root.querySelector('#supLastName').value.trim();
        const fullName = [firstName, middleName, lastName].filter(Boolean).join(' ').toUpperCase();
        const supWorkEl = root.querySelector('#supWorkItem');
        const supSelOpt = supWorkEl ? supWorkEl.options[supWorkEl.selectedIndex] : null;
        const supWorkType = (supSelOpt && supSelOpt.dataset.wt) || (supWorkEl && supWorkEl.value.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
        const res = AlgoriseAttendance.upsertEmployeeWithAadhaar({
          existingCode: formState.existingCode,
          aadhaarNumber: root.querySelector('#supAadhaarNum').value,
          fileName: formState.fileName,
          fileType: formState.fileType,
          fileDataUrl: formState.fileDataUrl,
          backFileName: formState.backFileName,
          backFileType: formState.backFileType,
          backFileDataUrl: formState.backFileDataUrl,
          photoDataUrl: formState.photoDataUrl,
          firstName,
          middleName,
          lastName,
          employee: fullName,
          dob: root.querySelector('#supDob').value,
          age: Number(root.querySelector('#supAge').value || 30),
          gender: root.querySelector('#supGender').value,
          fatherName: root.querySelector('#supFather').value,
          address: root.querySelector('#supAddress').value,
          dept: root.querySelector('#supDept').value,
          designation: root.querySelector('#supDesig').value,
          workType: supWorkType,
          machineOrWork: supWorkEl ? supWorkEl.value : 'Folding Line 1',
          basic: 13500
        });
        if (res.error) {
          toast(res.message, 'danger');
          return;
        }
        if (root.querySelector('#supMarkPresentNow').checked) {
          AlgoriseAttendance.recordPunch({
            code: res.code,
            employee: res.employee,
            dept: res.dept,
            designation: res.designation,
            workType: res.workType,
            machineOrWork: res.machineOrWork,
            dutyHours: 12,
            method: 'Supervisor Phone Onboarding',
            type: 'CHECK_IN',
            location: 'JMFU2 Supervisor Phone',
            bypassCooldown: true
          });
        }
        stopCam();
        toast(`Saved ${res.employee} (ID: ${res.code}) & updated Attendance!`, 'success');
        activeTab = 'attendance';
        formState.existingCode = '';
        render();
      };

      // Attendance tab listeners
      const supManSel = root.querySelector('#supManEmpSel');
      if (supManSel) syncEmployeePickerSelection(supManSel);
      const supManWt = root.querySelector('#supManWtSel');
      const supManMach = root.querySelector('#supManMachSel');
      const supManDept = root.querySelector('#supManDeptSel');
      function refreshSupMach() {
        if (!supManMach) return;
        supManMach.innerHTML = renderCascadedWorkOptions(
          supManDept ? supManDept.value : 'ALL',
          supManWt ? supManWt.value : 'Machine',
          supManMach.value,
          false
        );
      }
      if (supManWt) supManWt.onchange = refreshSupMach;
      if (supManDept) supManDept.onchange = refreshSupMach;
      const btnSupManSubmit = root.querySelector('#btnSupManSubmit');
      if (btnSupManSubmit) {
        btnSupManSubmit.onclick = () => {
          const code = supManSel ? supManSel.value : '';
          if (!code) { toast('Select an employee first.', 'warning'); return; }
          const machEl = root.querySelector('#supManMachSel');
          const mOpt = machEl && machEl.options[machEl.selectedIndex];
          const workType = (supManWt && supManWt.value) || (mOpt && mOpt.dataset.wt) || (machEl.value.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
          const dVal = root.querySelector('#supManDateIn').value || today;
          const shVal = root.querySelector('#supManShiftSel').value;
          AlgoriseAttendance.recordPunch({
            code,
            date: dVal,
            shift: shVal,
            dept: root.querySelector('#supManDeptSel').value,
            designation: root.querySelector('#supManDesigSel').value,
            workType,
            machineOrWork: machEl.value,
            dutyHours: Number(root.querySelector('#supManHrsIn').value || 12),
            type: root.querySelector('#supManTypeSel').value,
            method: 'Supervisor Mobile Punch',
            location: 'JMFU2 Supervisor Phone',
            bypassCooldown: true
          });
          supAttDate = dVal;
          toast(`Punch saved for ${code} on ${dVal} (${shVal})`, 'success');
          render();
        };
      }
      const supAttDateEl = root.querySelector('#supAttDate');
      if (supAttDateEl) supAttDateEl.onchange = e => { supAttDate = e.target.value || today; render(); };
      const supAttShiftEl = root.querySelector('#supAttShift');
      if (supAttShiftEl) supAttShiftEl.onchange = e => { supShiftFilter = e.target.value; render(); };
      const attDept = root.querySelector('#supAttDept');
      if (attDept) {
        attDept.value = deptFilter;
        attDept.onchange = e => { deptFilter = e.target.value; render(); };
      }
      const attSearch = root.querySelector('#supAttSearch');
      if (attSearch) attSearch.oninput = e => { searchQ = e.target.value.trim().toLowerCase(); rerenderPreservingFocus(render); };
      bindPunchListActions(root, render);

      root.querySelectorAll('.sup-att-btn').forEach(b => {
        b.onclick = () => {
          const code = b.dataset.code;
          const st = b.dataset.st;
          const ptype = b.dataset.ptype;
          if (ptype) {
            AlgoriseAttendance.recordPunch({ code, type: ptype, method: 'Supervisor Phone Tap', location: 'JMFU2 Mobile', bypassCooldown: true });
          } else {
            AlgoriseAttendance.markMuster(code, { status: st, source: 'Supervisor Phone Tap' }, today);
          }
          toast(`${st} recorded for ${code}`, 'success');
          render();
        };
      });
      root.querySelectorAll('.sup-edit-btn').forEach(b => {
        b.onclick = () => {
          const emp = roster.find(x => x.code === b.dataset.code);
          loadEmployeeIntoForm(emp);
        };
      });
    }
    render();
  }

  // Hierarchical Team & Role Management (users.html, user-management.html, roles.html)
  function mountTeamRolesPage(root) {
    let roleFilter = 'ALL';
    let searchQ = '';
    const ROLE_LIST = [
      { key: 'developer', level: 0, label: 'Developer (Root)' },
      { key: 'admin', level: 1, label: 'Factory Owner (Admin)' },
      { key: 'manager', level: 2, label: 'Senior Manager' },
      { key: 'incharge', level: 3, label: 'In-Charge' },
      { key: 'supervisor', level: 4, label: 'Supervisor' },
      { key: 'employee', level: 5, label: 'Employee' },
      { key: 'canteen', level: 6, label: 'Canteen' }
    ];

    function getActorInfo() {
      const sess = window.AlgoriseRBAC && typeof window.AlgoriseRBAC.getSession === 'function' ? window.AlgoriseRBAC.getSession() : null;
      const u = (sess && sess.user) || {};
      return {
        level: u.roleLevel !== undefined ? Number(u.roleLevel) : 1,
        label: u.roleLabel || 'Admin',
        name: u.name || 'Administrator'
      };
    }

    function render() {
      const actor = getActorInfo();
      const accounts = AlgoriseAttendance.getRoleAccounts ? AlgoriseAttendance.getRoleAccounts() : [];
      const creatableRoles = ROLE_LIST.filter(r => AlgoriseAttendance.canManageRole(actor.level, r.level));
      const filtered = accounts.filter(a =>
        (roleFilter === 'ALL' || a.roleKey === roleFilter) &&
        (!searchQ || (a.name || '').toLowerCase().includes(searchQ) || (a.email || '').toLowerCase().includes(searchQ) || (a.dept || '').toLowerCase().includes(searchQ) || (a.empCode || '').toLowerCase().includes(searchQ))
      );

      root.innerHTML = `
        ${breadcrumbHtml('Hierarchical Role & Supervisor Access Control (L0 - L6)')}
        ${kpiRowHtml([
          { label: 'Your Authority Tier', value: `L${actor.level} ${actor.label}`, color: '#0f766e', sub: `Can create/change ${creatableRoles.length} tier(s)` },
          { label: 'Total Portal Accounts', value: accounts.length, color: '#0f172a', sub: 'Persisted & Active on Login' },
          { label: 'Supervisors (L4)', value: accounts.filter(a => a.roleKey === 'supervisor' && a.active !== false).length, color: '#2563eb', sub: 'Phone Onboarding & Attendance' },
          { label: 'Managers & In-Charge', value: accounts.filter(a => (a.roleKey === 'manager' || a.roleKey === 'incharge') && a.active !== false).length, color: '#15803d', sub: 'Supervisory Command Chain' }
        ])}
        <div class="alert alert-info py-2 px-3 small mb-3 border-0 shadow-sm" style="border-radius:10px;">
          <strong>Hierarchy Rule:</strong> Logged in as <strong>${esc(actor.name)} (L${actor.level} ${esc(actor.label)})</strong>. You can create new accounts and change roles for: <strong>${esc(creatableRoles.map(r => 'L' + r.level + ' ' + r.label).join(', '))}</strong>. Upper/peer tiers remain protected.
        </div>
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body">
            <div class="row g-2 align-items-end">
              <div class="col-md-3">
                <label class="form-label small fw-semibold mb-1">Filter Role Tier</label>
                <select id="roleTierFilterSel" class="form-select form-select-sm">
                  <option value="ALL">All Tiers (L0 - L6)</option>
                  ${ROLE_LIST.map(r => `<option value="${esc(r.key)}">L${r.level} ${esc(r.label)}</option>`).join('')}
                </select>
              </div>
              <div class="col-md-5">
                <label class="form-label small fw-semibold mb-1">Search Name / Login ID / Department</label>
                <input type="text" id="roleSearchIn" class="form-control form-control-sm" placeholder="Search user, supervisor, email..." value="${esc(searchQ)}">
              </div>
              <div class="col-md-4 d-flex gap-2 justify-content-md-end">
                ${creatableRoles.length ? '<button type="button" id="btnOpenCreateRoleAcc" class="btn btn-sm btn-primary fw-semibold">+ Create Supervisor / User</button>' : ''}
              </div>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive">
            <table class="table table-hover align-middle mb-0">
              <thead class="table-light">
                <tr>
                  <th>Name &amp; Department</th><th>Login ID / Password</th><th>Current Role</th>
                  <th>Change Role (Underlyings)</th><th>Status</th><th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${filtered.map(a => {
                  const canManage = AlgoriseAttendance.canManageRole(actor.level, a.roleLevel);
                  const active = a.active !== false;
                  return `
                  <tr data-acc-id="${esc(a.id)}">
                    <td>
                      <div class="fw-semibold">${esc(a.name)}</div>
                      <div class="text-muted small">${esc(a.dept || 'OPERATIONS')}${a.empCode ? ' &bull; ID: ' + esc(a.empCode) : ''}</div>
                    </td>
                    <td>
                      <div class="small fw-semibold">${esc(a.email)}</div>
                      <div class="text-muted font-monospace" style="font-size:11px;">Pass: ${canManage ? esc(a.pass) : '••••••••'}</div>
                    </td>
                    <td><span class="badge ${a.roleLevel <= 1 ? 'bg-danger' : a.roleLevel <= 3 ? 'bg-primary' : a.roleLevel === 4 ? 'bg-success' : 'bg-secondary'}">L${a.roleLevel} ${esc(a.roleLabel || a.roleKey)}</span></td>
                    <td>
                      ${canManage ? `
                        <select class="form-select form-select-sm role-inline-sel" style="min-width:165px;">
                          ${creatableRoles.map(r => `<option value="${esc(r.key)}" ${a.roleKey === r.key ? 'selected' : ''}>L${r.level} ${esc(r.label)}</option>`).join('')}
                        </select>
                      ` : '<span class="text-muted small">Protected Tier</span>'}
                    </td>
                    <td><span class="badge ${active ? 'bg-success bg-opacity-75' : 'bg-secondary'}">${active ? 'Active' : 'Disabled'}</span></td>
                    <td>
                      ${canManage ? `
                        <div class="d-flex gap-1">
                          <button type="button" class="btn btn-xs btn-sm btn-outline-primary role-edit-btn">Edit</button>
                          <button type="button" class="btn btn-xs btn-sm ${active ? 'btn-outline-warning' : 'btn-outline-success'} role-toggle-btn">${active ? 'Disable' : 'Enable'}</button>
                        </div>
                      ` : '<span class="text-muted small">Read Only</span>'}
                    </td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="roleAccountModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header">
              <h5 class="modal-title fw-bold" id="roleModalTitle">Create / Update Subordinate Account</h5>
              <button type="button" class="btn-close" data-bs-dismiss="modal" onclick="AlgorisePages.closeModal('roleAccountModal')"></button>
            </div>
            <div class="modal-body">
              <input type="hidden" id="accIdIn" value="">
              <div class="row g-2 mb-2">
                <div class="col-7">
                  <label class="form-label small fw-semibold">Full Name</label>
                  <input id="accNameIn" class="form-control form-control-sm" placeholder="e.g. Rajesh Patel">
                </div>
                <div class="col-5">
                  <label class="form-label small fw-semibold">Role Tier</label>
                  <select id="accRoleSel" class="form-select form-select-sm">
                    ${creatableRoles.map(r => `<option value="${esc(r.key)}">L${r.level} ${esc(r.label)}</option>`).join('')}
                  </select>
                </div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-6">
                  <label class="form-label small fw-semibold">Login Email / User ID</label>
                  <input id="accEmailIn" class="form-control form-control-sm" placeholder="sup2@algorise-ai.com">
                </div>
                <div class="col-6">
                  <label class="form-label small fw-semibold">Password</label>
                  <input id="accPassIn" class="form-control form-control-sm" placeholder="Pass@123">
                </div>
              </div>
              <div class="row g-2 mb-2">
                <div class="col-6">
                  <label class="form-label small fw-semibold">Department</label>
                  <select id="accDeptSel" class="form-select form-select-sm">${deptOptionsHtml(false)}</select>
                </div>
                <div class="col-6">
                  <label class="form-label small fw-semibold">Employee Aadhaar Code (Optional)</label>
                  <input id="accEmpCodeIn" class="form-control form-control-sm" placeholder="12-digit Aadhaar ID">
                </div>
              </div>
              <div class="form-check form-switch mt-2">
                <input class="form-check-input" type="checkbox" id="accActiveChk" checked>
                <label class="form-check-label small fw-semibold" for="accActiveChk">Account Active (Can Sign In)</label>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('roleAccountModal')">Cancel</button>
              <button type="button" id="btnSaveRoleAccount" class="btn btn-sm btn-primary">Save Account &amp; Role</button>
            </div>
          </div></div>
        </div>`;

      root.querySelector('#roleTierFilterSel').value = roleFilter;
      root.querySelector('#roleTierFilterSel').onchange = e => { roleFilter = e.target.value; render(); };
      root.querySelector('#roleSearchIn').oninput = e => { searchQ = e.target.value.trim().toLowerCase(); rerenderPreservingFocus(render); };

      const createBtn = root.querySelector('#btnOpenCreateRoleAcc');
      if (createBtn) {
        createBtn.onclick = () => {
          root.querySelector('#roleModalTitle').textContent = 'Create Supervisor / Subordinate Account';
          root.querySelector('#accIdIn').value = '';
          root.querySelector('#accNameIn').value = '';
          root.querySelector('#accEmailIn').value = '';
          root.querySelector('#accPassIn').value = '';
          root.querySelector('#accEmpCodeIn').value = '';
          root.querySelector('#accActiveChk').checked = true;
          const rSel = root.querySelector('#accRoleSel');
          if (creatableRoles.some(r => r.key === 'supervisor')) rSel.value = 'supervisor';
          openModal('roleAccountModal');
        };
      }

      root.querySelectorAll('.role-inline-sel').forEach(sel => {
        sel.onchange = () => {
          const accId = sel.closest('tr').dataset.accId;
          const res = AlgoriseAttendance.changeUserRole(accId, sel.value, actor.level);
          if (res && res.error) {
            toast(res.message, 'danger');
          } else {
            toast(`Updated role for ${res.name} to L${res.roleLevel} ${res.roleLabel}`, 'success');
          }
          render();
        };
      });

      root.querySelectorAll('.role-edit-btn').forEach(btn => {
        btn.onclick = () => {
          const accId = btn.closest('tr').dataset.accId;
          const acc = accounts.find(x => x.id === accId);
          if (!acc) return;
          root.querySelector('#roleModalTitle').textContent = `Edit Account: ${acc.name}`;
          root.querySelector('#accIdIn').value = acc.id;
          root.querySelector('#accNameIn').value = acc.name || '';
          root.querySelector('#accRoleSel').value = acc.roleKey || 'supervisor';
          root.querySelector('#accEmailIn').value = acc.email || '';
          root.querySelector('#accPassIn').value = acc.pass || '';
          root.querySelector('#accDeptSel').value = acc.dept || 'FOLDING';
          root.querySelector('#accEmpCodeIn').value = acc.empCode || '';
          root.querySelector('#accActiveChk').checked = acc.active !== false;
          openModal('roleAccountModal');
        };
      });

      root.querySelectorAll('.role-toggle-btn').forEach(btn => {
        btn.onclick = () => {
          const accId = btn.closest('tr').dataset.accId;
          const res = AlgoriseAttendance.toggleUserAccountActive(accId, actor.level);
          if (res && res.error) {
            toast(res.message, 'danger');
          } else {
            toast(`${res.name} is now ${res.active ? 'Active' : 'Disabled'}`, 'info');
          }
          render();
        };
      });

      root.querySelector('#btnSaveRoleAccount').onclick = () => {
        const res = AlgoriseAttendance.upsertRoleAccount({
          id: root.querySelector('#accIdIn').value || undefined,
          name: root.querySelector('#accNameIn').value,
          roleKey: root.querySelector('#accRoleSel').value,
          email: root.querySelector('#accEmailIn').value,
          pass: root.querySelector('#accPassIn').value || 'Pass@123',
          dept: root.querySelector('#accDeptSel').value,
          empCode: root.querySelector('#accEmpCodeIn').value,
          active: root.querySelector('#accActiveChk').checked
        }, actor.level);
        if (res && res.error) {
          toast(res.message, 'danger');
          return;
        }
        closeModal('roleAccountModal');
        toast(`Saved ${res.name} (L${res.roleLevel} ${res.roleLabel}) — Login ready!`, 'success');
        render();
      };
    }
    render();
  }

  function mountMastersManagerPage(root, initialTab) {
    const isSup = isSupervisorSession();
    const ALL_MASTER_TABS = [
      { key: 'company', label: 'Companies', singular: 'Company', extra1Label: 'Owner / Head', extra1Key: 'owner', extra2Label: 'Phone', extra2Key: 'phone', extra3Label: 'Email', extra3Key: 'email' },
      { key: 'branch', label: 'Branches / Units', singular: 'Branch', extra1Label: 'Company', extra1Key: 'company', extra2Label: 'Location / Address', extra2Key: 'location', extra3Label: 'Phone', extra3Key: 'phone' },
      { key: 'department', label: 'Departments', singular: 'Department', extra1Label: 'Branch', extra1Key: 'branch', extra2Label: 'Department Head', extra2Key: 'head' },
      { key: 'machine', label: 'Machines & Clerical', singular: 'Machine / Work', extra1Label: 'Work Type', extra1Key: 'workType', extra2Label: 'Department', extra2Key: 'dept', extra3Label: 'Rate / Day (INR)', extra3Key: 'ratePerDay' },
      { key: 'designation', label: 'Designations / Posts', singular: 'Designation', extra1Label: 'Department Scope', extra1Key: 'dept' }
    ];
    const MASTER_TABS = isSup
      ? ALL_MASTER_TABS.filter(t => t.key === 'department' || t.key === 'machine' || t.key === 'designation')
      : ALL_MASTER_TABS;
    let activeTab = MASTER_TABS.some(t => t.key === initialTab) ? initialTab : MASTER_TABS[0].key;
    let searchQ = '';

    function masterRowsHtml(filtered, spec) {
      return filtered.map(item => `
        <tr class="alg-lazy-row" data-master-id="${esc(item.id)}">
          <td class="font-monospace small text-muted">${esc(item.id)}</td>
          <td class="fw-bold">${esc(item.name)}</td>
          <td>${esc(item[spec.extra1Key] || '-')}</td>
          ${spec.extra2Label ? `<td>${esc(item[spec.extra2Key] || '-')}</td>` : ''}
          ${spec.extra3Label ? `<td class="tabular-nums">${esc(item[spec.extra3Key] || '-')}</td>` : ''}
          <td><span class="badge ${item.status === 'Inactive' ? 'bg-secondary' : 'bg-success'}">${esc(item.status || 'Active')}</span></td>
          <td class="text-end text-nowrap">
            <button type="button" class="btn btn-xs btn-outline-primary master-edit-btn me-1">Edit</button>
            <button type="button" class="btn btn-xs btn-outline-danger master-del-btn">Delete</button>
          </td>
        </tr>
      `).join('') || `<tr><td colspan="7" class="text-center text-muted py-4">No entries found. Click + Add ${esc(spec.singular)}.</td></tr>`;
    }

    function render() {
      const spec = MASTER_TABS.find(t => t.key === activeTab) || MASTER_TABS[0];
      const allItems = AlgoriseAttendance.getMasterList(spec.key);
      const getFiltered = () => allItems.filter(x => !searchQ || JSON.stringify(x).toLowerCase().includes(searchQ));
      const filtered = getFiltered();
      const companies = AlgoriseAttendance.getCompanies ? AlgoriseAttendance.getCompanies().map(c => c.name) : ['Process House HRMS'];
      const branches = AlgoriseAttendance.getBranches ? AlgoriseAttendance.getBranches().map(b => b.name) : ['JMFU2 (Tantithaiya)'];
      const depts = AlgoriseAttendance.getDepartments ? AlgoriseAttendance.getDepartments().map(d => d.name) : ['FOLDING'];

      root.innerHTML = `
        ${breadcrumbHtml(`${spec.label} Master (Add / Edit / Delete • Auto-Synced)`)}
        <ul class="nav nav-pills mb-3 gap-2">
          ${MASTER_TABS.map(t => `
            <li class="nav-item">
              <button type="button" class="btn btn-sm ${t.key === activeTab ? 'btn-primary fw-bold' : 'btn-outline-secondary'}" data-master-tab="${t.key}">
                ${esc(t.label)} (${AlgoriseAttendance.getMasterList(t.key).length})
              </button>
            </li>
          `).join('')}
        </ul>
        <div class="card border-0 shadow-sm mb-3" style="border-radius:12px;">
          <div class="card-body d-flex flex-wrap justify-content-between align-items-center gap-2 py-2.5">
            <div class="input-group input-group-sm" style="max-width:340px;">
              <span class="input-group-text bg-light">Search</span>
              <input id="masterSearchIn" class="form-control" value="${esc(searchQ)}" placeholder="Search ${esc(spec.label.toLowerCase())}...">
            </div>
            <div class="d-flex flex-wrap gap-2">
              <button type="button" id="btnMasterBulkExport" class="btn btn-sm btn-outline-primary">Export CSV</button>
              <button type="button" id="btnMasterBulkImport" class="btn btn-sm btn-outline-dark">Bulk Import CSV</button>
              <button type="button" id="btnMasterAdd" class="btn btn-sm btn-primary fw-bold">+ Add ${esc(spec.singular)}</button>
            </div>
          </div>
        </div>
        <div class="card border-0 shadow-sm" style="border-radius:12px;">
          <div class="table-responsive alg-sticky-table" tabindex="0" role="region" aria-label="${esc(spec.label)} Master Table">
            <table class="table table-hover align-middle mb-0" style="font-size:13px;">
              <thead class="table-light">
                <tr>
                  <th scope="col">ID</th>
                  <th scope="col">Name</th>
                  <th scope="col">${esc(spec.extra1Label)}</th>
                  ${spec.extra2Label ? `<th scope="col">${esc(spec.extra2Label)}</th>` : ''}
                  ${spec.extra3Label ? `<th scope="col">${esc(spec.extra3Label)}</th>` : ''}
                  <th scope="col">Status</th>
                  <th scope="col" class="text-end">Actions</th>
                </tr>
              </thead>
              <tbody id="masterTbody">
                ${masterRowsHtml(filtered, spec)}
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal fade" id="masterBulkImportModal" tabindex="-1">
          <div class="modal-dialog modal-lg"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title fw-bold">Bulk Import ${esc(spec.label)} (CSV)</h5><button type="button" class="btn-close" onclick="AlgorisePages.closeModal('masterBulkImportModal')"></button></div>
            <div class="modal-body">
              <p class="small text-muted mb-2">Upload a <code>.csv</code> file or paste rows with headers: <code>ID,Name,Work Type / Owner / Branch,Department / Location,Rate Per Day,Status</code></p>
              <input type="file" id="masterBulkCsvFile" accept=".csv,.txt" class="form-control form-control-sm mb-2">
              <textarea id="masterBulkCsvText" rows="6" class="form-control form-control-sm font-monospace" placeholder="ID,Name,Work Type,Department,Rate Per Day,Status&#10;,STENTER-4,Machine,DYEING DEPT (Y),540,Active"></textarea>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('masterBulkImportModal')">Cancel</button>
              <button type="button" id="btnRunMasterBulkImport" class="btn btn-sm btn-primary fw-bold">Import ${esc(spec.label)}</button>
            </div>
          </div></div>
        </div>
        <div class="modal fade" id="masterCrudModal" tabindex="-1">
          <div class="modal-dialog"><div class="modal-content">
            <div class="modal-header">
              <h5 class="modal-title" id="masterModalTitle">Add ${esc(spec.singular)}</h5>
              <button type="button" class="btn-close" onclick="AlgorisePages.closeModal('masterCrudModal')"></button>
            </div>
            <div class="modal-body">
              <input type="hidden" id="mIdIn">
              <div class="mb-2">
                <label class="form-label small fw-semibold">${esc(spec.singular)} Name *</label>
                <input id="mNameIn" class="form-control form-control-sm" placeholder="Enter ${esc(spec.singular.toLowerCase())} name">
              </div>
              <div class="mb-2">
                <label class="form-label small fw-semibold">${esc(spec.extra1Label)}</label>
                ${spec.key === 'machine'
                  ? `<select id="mExtra1In" class="form-select form-select-sm"><option value="Machine">Machine</option><option value="Clerical Work">Clerical Work</option></select>`
                  : spec.key === 'branch'
                    ? `<select id="mExtra1In" class="form-select form-select-sm">${companies.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('')}</select>`
                    : spec.key === 'department'
                      ? `<select id="mExtra1In" class="form-select form-select-sm">${branches.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('')}</select>`
                      : `<input id="mExtra1In" class="form-control form-control-sm" placeholder="${esc(spec.extra1Label)}">`
                }
              </div>
              ${spec.extra2Label ? `
                <div class="mb-2">
                  <label class="form-label small fw-semibold">${esc(spec.extra2Label)}</label>
                  ${spec.key === 'machine'
                    ? `<select id="mExtra2In" class="form-select form-select-sm">${depts.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('')}</select>`
                    : `<input id="mExtra2In" class="form-control form-control-sm" placeholder="${esc(spec.extra2Label)}">`
                  }
                </div>` : ''}
              ${spec.extra3Label ? `
                <div class="mb-2">
                  <label class="form-label small fw-semibold">${esc(spec.extra3Label)}</label>
                  <input id="mExtra3In" class="form-control form-control-sm" placeholder="${esc(spec.extra3Label)}">
                </div>` : ''}
              <div class="mb-1">
                <label class="form-label small fw-semibold">Status</label>
                <select id="mStatusIn" class="form-select form-select-sm">
                  <option value="Active">Active (Shown in Manual Punch &amp; Forms)</option>
                  <option value="Inactive">Inactive (Hidden)</option>
                </select>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-sm btn-secondary" onclick="AlgorisePages.closeModal('masterCrudModal')">Cancel</button>
              <button type="button" id="btnSaveMasterItem" class="btn btn-sm btn-primary fw-bold">Save &amp; Sync</button>
            </div>
          </div></div>
        </div>`;

      function bindMasterRowActions() {
        root.querySelectorAll('.master-edit-btn').forEach(btn => {
          btn.onclick = () => {
            const id = btn.closest('tr').dataset.masterId;
            const item = allItems.find(x => x.id === id);
            if (!item) return;
            root.querySelector('#masterModalTitle').textContent = `Edit ${spec.singular}: ${item.name}`;
            root.querySelector('#mIdIn').value = item.id;
            root.querySelector('#mNameIn').value = item.name || '';
            const e1 = root.querySelector('#mExtra1In');
            if (e1) e1.value = item[spec.extra1Key] || '';
            const e2 = root.querySelector('#mExtra2In');
            if (e2 && spec.extra2Key) e2.value = item[spec.extra2Key] || '';
            const e3 = root.querySelector('#mExtra3In');
            if (e3 && spec.extra3Key) e3.value = item[spec.extra3Key] || '';
            root.querySelector('#mStatusIn').value = item.status || 'Active';
            openModal('masterCrudModal');
          };
        });
        root.querySelectorAll('.master-del-btn').forEach(btn => {
          btn.onclick = () => {
            const id = btn.closest('tr').dataset.masterId;
            const item = allItems.find(x => x.id === id);
            if (!confirm(`Delete "${item ? item.name : id}" across all devices?`)) return;
            AlgoriseAttendance.deleteMasterItem(spec.key, id);
            toast(`Deleted "${item ? item.name : id}" — syncing across devices.`, 'info');
            render();
          };
        });
      }

      window._algPageRerender = render;
      root.querySelectorAll('[data-master-tab]').forEach(btn => {
        btn.onclick = () => { activeTab = btn.dataset.masterTab; searchQ = ''; render(); };
      });
      root.querySelector('#masterSearchIn').oninput = debounce(e => {
        searchQ = e.target.value.trim().toLowerCase();
        const tb = root.querySelector('#masterTbody');
        if (tb) {
          tb.innerHTML = masterRowsHtml(getFiltered(), spec);
          bindMasterRowActions();
        }
      }, 120);
      root.querySelector('#btnMasterBulkExport').onclick = () => downloadFile(`JMFU2_${spec.key}_Master.csv`, AlgoriseAttendance.exportMastersCsv(spec.key));
      root.querySelector('#btnMasterBulkImport').onclick = () => openModal('masterBulkImportModal');
      root.querySelector('#masterBulkCsvFile').onchange = e => {
        const f = e.target.files && e.target.files[0];
        if (!f) return;
        const r = new FileReader();
        r.onload = ev => { root.querySelector('#masterBulkCsvText').value = ev.target.result || ''; };
        r.readAsText(f);
      };
      root.querySelector('#btnRunMasterBulkImport').onclick = () => {
        const res = AlgoriseAttendance.bulkImportMastersCsv(spec.key, root.querySelector('#masterBulkCsvText').value);
        if (res && res.error) { toast(res.message, 'danger'); return; }
        closeModal('masterBulkImportModal');
        toast(`Imported ${res.imported} ${spec.label} item(s).`, 'success');
        render();
      };
      root.querySelector('#btnMasterAdd').onclick = () => {
        root.querySelector('#masterModalTitle').textContent = `+ Add ${spec.singular}`;
        root.querySelector('#mIdIn').value = '';
        root.querySelector('#mNameIn').value = '';
        const e1 = root.querySelector('#mExtra1In');
        if (e1 && e1.tagName === 'INPUT') e1.value = '';
        const e2 = root.querySelector('#mExtra2In');
        if (e2 && e2.tagName === 'INPUT') e2.value = '';
        const e3 = root.querySelector('#mExtra3In');
        if (e3) e3.value = '';
        root.querySelector('#mStatusIn').value = 'Active';
        openModal('masterCrudModal');
      };
      bindMasterRowActions();
      root.querySelector('#btnSaveMasterItem').onclick = () => {
        const payload = {
          id: root.querySelector('#mIdIn').value || undefined,
          name: root.querySelector('#mNameIn').value,
          status: root.querySelector('#mStatusIn').value || 'Active'
        };
        const e1 = root.querySelector('#mExtra1In');
        if (e1) payload[spec.extra1Key] = e1.value;
        const e2 = root.querySelector('#mExtra2In');
        if (e2 && spec.extra2Key) payload[spec.extra2Key] = e2.value;
        const e3 = root.querySelector('#mExtra3In');
        if (e3 && spec.extra3Key) payload[spec.extra3Key] = e3.value;
        const res = AlgoriseAttendance.upsertMasterItem(spec.key, payload);
        if (res && res.error) { toast(res.message, 'danger'); return; }
        closeModal('masterCrudModal');
        toast(`Saved ${res.name} (auto-syncing to all devices)!`, 'success');
        render();
      };
    }
    render();
  }

  function autoMount() {
    bindGlobalEmployeePickerEvents();
    if (window.AlgoriseRBAC && typeof window.AlgoriseRBAC.canAccessCurrentPage === 'function' && !window.AlgoriseRBAC.canAccessCurrentPage()) {
      return;
    }
    const page = (window.location.pathname.split('/').pop() || '').toLowerCase();
    const root = document.getElementById('algoriseDynamicRoot') || document.querySelector('.page-content');
    if (!root || root.dataset.algRbacBlocked === '1') return;

    const map = {
      'attendance.html': mountAttendancePage,
      'attendance-logs.html': mountAttendanceLogsPage,
      'attendance-report.html': mountAttendanceReportPage,
      'monthly-report.html': mountMonthlyReportPage,
      'attendance-settings.html': mountAttendanceSettingsPage,
      'biometric-devices.html': mountBiometricDevicesPage,
      'qr.html': mountQrPage,
      'nfc.html': mountNfcPage,
      'office-times.html': mountOfficeTimesPage,
      'daily-credit.html': mountDailyCreditPage,
      'location-logs.html': mountLocationLogsPage,
      'advance-salaries.html': mountAdvanceSalariesPage,
      'tax-report.html': mountTaxReportPage,
      'employee-salaries.html': mountEmployeeSalariesPage,
      'employee-loans.html': mountEmployeeLoansPage,
      'reimbursements.html': mountReimbursementsPage,
      'tadas.html': mountTadasPage,
      'salary-components.html': mountSalaryComponentsPage,
      'supervisor-payroll-sheet.html': mountSupervisorSheetPage,
      'payroll-management.html': mountPayrollManagementPage,
      'employees.html': mountEmployeesDirectoryPage,
      'employee-master.html': mountEmployeesDirectoryPage,
      'employee-management.html': mountEmployeesDirectoryPage,
      'employee-create.html': mountEmployeeCreatePage,
      'canteen.html': mountCanteenPage,
      'supervisor.html': mountSupervisorPhoneView,
      'users.html': mountTeamRolesPage,
      'user-management.html': mountTeamRolesPage,
      'roles.html': mountTeamRolesPage,
      'companies.html': r => mountMastersManagerPage(r, 'company'),
      'company.html': r => mountMastersManagerPage(r, 'company'),
      'company-management.html': r => mountMastersManagerPage(r, 'company'),
      'branches.html': r => mountMastersManagerPage(r, 'branch'),
      'departments.html': r => mountMastersManagerPage(r, 'department'),
      'machines.html': r => mountMastersManagerPage(r, 'machine'),
      'posts.html': r => mountMastersManagerPage(r, 'designation')
    };
    const fn = map[page];
    if (fn) {
      window._algPageRerender = null;
      fn(root);
      if (!window._algPagesCloudSyncBound) {
        window._algPagesCloudSyncBound = true;
        window.addEventListener('algorise:cloud-synced', () => {
          if (document.querySelector('.modal.show')) return;
          const tag = document.activeElement && document.activeElement.tagName;
          if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
          if (typeof window._algPageRerender === 'function') window._algPageRerender();
          else fn(root);
        });
      }
    }
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('click', e => {
      const qmBtn = e.target && e.target.closest ? e.target.closest('[data-open-quick-master]') : null;
      if (qmBtn) {
        e.preventDefault();
        openQuickMasterModal(qmBtn.getAttribute('data-open-quick-master') || 'department');
      }
    });
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', autoMount);
    } else {
      autoMount();
    }
  }

  return { closeModal, openModal, autoMount, filterRosterByQuery, openQuickMasterModal };
})();

if (typeof window !== 'undefined') {
  window.AlgorisePages = AlgorisePages;
}
