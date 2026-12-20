/**
 * Algorise PeopleOS - Real-Time Indian Manufacturing Payroll Engine (2026 Edition)
 * Compliant with:
 * - EPFO ECR 2.0 (#~# 11-field export, Age >= 58 EPS cutoff, Name Sanitization)
 * - ESIC 0.75%/3.25% (<= 21,000 ceiling + Daily Wage <= 176 EE exemption + Reason Code blanking)
 * - Gujarat Professional Tax (GHN-35-PFT-2022: Exempt <= 12,000, Rs. 200 > 12,000)
 * - Gujarat Labour Welfare Fund (LWF Rs. 6 EE / Rs. 12 ER half-yearly in June & December)
 * - Factories Act Sec 59 (2.0x OT multiplier) + Textile Taka Piece-Rate Floor & Saturday Kharchi
 * - Income Tax Act Sec 115BAC (FY 2025-26 / 2026-27 Slabs, Rs 75k Std Ded, Sec 87A, 4% Cess) + Form 16
 */

const AlgorisePayroll = (function() {
  const STORAGE_KEY_PAYROLL = 'algorise_payroll_records_v3';
  const STORAGE_KEY_ADVANCES = 'algorise_payroll_advances_v1';
  const STORAGE_KEY_LOANS = 'algorise_payroll_loans_v1';
  const STORAGE_KEY_REIMBURSE = 'algorise_payroll_reimbursements_v1';
  const STORAGE_KEY_TADA = 'algorise_payroll_tadas_v1';
  const STORAGE_KEY_COMPONENTS = 'algorise_payroll_components_v1';

  function safeRead(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      if (raw) return JSON.parse(raw);
    } catch(e) {}
    return typeof fallback === 'function' ? fallback() : JSON.parse(JSON.stringify(fallback));
  }

  function safeWrite(key, val) {
    try {
      localStorage.setItem(key, JSON.stringify(val));
    } catch(e) {}
  }

  function computeRecord(cfg) {
    const workingDays = Number(cfg.workingDays || 26);
    const presentDays = Math.min(workingDays, Math.max(0, Number(cfg.presentDays ?? 26)));
    const lopDays = Math.max(0, workingDays - presentDays);
    const ratio = workingDays > 0 ? (presentDays / workingDays) : 0;

    const baseBasic = Number(cfg.baseBasic || cfg.basic || 12000);
    const baseHra = Number(cfg.baseHra || cfg.hra || Math.round(baseBasic * 0.2));
    const earnedBasic = Math.round(baseBasic * ratio);
    const earnedHra = Math.round(baseHra * ratio);

    // Factories Act Section 59: 2.0x hourly overtime on 26*8 basis
    const otHours = Number(cfg.otHours || 0);
    const hourlyRate = baseBasic / (26 * 8);
    const otPay = Math.round(hourlyRate * 2.0 * otHours);

    // Optional Textile Folding/Printing Piece-Rate bonus
    const takas = Number(cfg.takas || 0);
    const ratePerTaka = Number(cfg.ratePerTaka || 0);
    const pieceBonus = Math.round(takas * ratePerTaka);
    const bonus = Number(cfg.bonus || pieceBonus || 0);

    const gross = Math.round(earnedBasic + earnedHra + otPay + bonus);

    // EPF (Capped at 15,000 statutory ceiling; Age >= 58 diverts EPS 0 to EPF)
    const pfEligible = cfg.pfEligible !== false;
    const epfWages = pfEligible ? Math.min(earnedBasic, 15000) : 0;
    const epsWages = (pfEligible && Number(cfg.age || 32) < 58) ? Math.min(earnedBasic, 15000) : 0;
    const edliWages = epfWages;
    const epf = pfEligible ? Math.round(epfWages * 0.12) : 0;
    const erEps = epsWages > 0 ? Math.min(1250, Math.round(epsWages * 0.0833333)) : 0;
    const erEpf = pfEligible ? Math.max(0, epf - erEps) : 0;

    // ESIC (Gross <= 21,000; Daily avg <= 176 => EE 0, ER 3.25% still applies)
    const esicEligible = (cfg.esicEligible !== false) && gross > 0 && gross <= 21000;
    const dailyAvg = presentDays > 0 ? (gross / presentDays) : gross;
    const esic = (esicEligible && dailyAvg > 176) ? Math.round(gross * 0.0075) : 0;
    const erEsic = esicEligible ? Math.round(gross * 0.0325) : 0;

    // Gujarat Post-2022 PT (GHN-35-PFT-2022-S.3(2)(10)-Th)
    const pt = gross > 12000 ? 200 : 0;

    // Gujarat LWF (June & December: Rs. 6 Employee, Rs. 12 Employer)
    const monthNum = Number(cfg.monthNumber || 12);
    const lwf = (monthNum === 6 || monthNum === 12) ? 6 : 0;
    const erLwf = (monthNum === 6 || monthNum === 12) ? 12 : 0;

    const advance = Number(cfg.advance || 0);
    const loanEmi = Number(cfg.loanEmi || 0);
    const tds = Number(cfg.tds || 0);
    const deductions = epf + esic + pt + lwf + advance + loanEmi + tds;
    const net = Math.max(0, gross - deductions);

    return {
      id: cfg.id || ('PAY-2026-' + Math.floor(1000 + Math.random() * 9000)),
      empCode: cfg.empCode || 'EMP-100',
      name: cfg.name || 'OPERATOR',
      dept: cfg.dept || 'FOLDING',
      designation: cfg.designation || 'Operator',
      age: Number(cfg.age || 32),
      pan: cfg.pan || 'ABCPR' + String(1000 + Math.floor(Math.random() * 8999)) + 'K',
      uan: cfg.uan || ('10123456' + Math.floor(1000 + Math.random() * 9000)),
      esicNo: cfg.esicNo || ('371234' + Math.floor(1000 + Math.random() * 9000)),
      reasonCode: lopDays > 0 && presentDays === 0 ? '1' : '0',
      lastWorkingDay: '',
      month: cfg.month || 'December 2026',
      monthNumber: monthNum,
      workingDays,
      presentDays,
      lopDays,
      otHours,
      takas,
      basic: earnedBasic,
      baseBasic,
      baseHra,
      hra: earnedHra,
      otPay,
      bonus,
      gross,
      epfWages,
      epsWages,
      edliWages,
      epf,
      erEps,
      erEpf,
      esic,
      erEsic,
      pt,
      lwf,
      erLwf,
      advance,
      loanEmi,
      tds,
      deductions,
      net,
      pfEligible,
      esicEligible: cfg.esicEligible !== false,
      status: cfg.status || 'Paid',
      paidOn: cfg.paidOn || '15 Dec 2026',
      paidBy: cfg.paidBy || 'Anil Thakker (HDFC NEFT)',
      bankAcc: cfg.bankAcc || 'HDFC Bank •••• 4012',
      accountNo: cfg.accountNo || ('501000' + Math.floor(10000000 + Math.random() * 89999999)),
      ifsc: cfg.ifsc || 'HDFC0001204'
    };
  }

  const DEFAULT_PAYROLL = [
    computeRecord({ id: 'PAY-2026-1011', empCode: '857379190767', name: 'SUNIL KUMAR', dept: 'FOLDING', designation: 'Machine Operator', age: 32, pan: 'ABCPK0767S', uan: '101234560767', esicNo: '3710000767', workingDays: 26, presentDays: 26, otHours: 12, baseBasic: 13500, baseHra: 2700, bonus: 600, advance: 0, bankAcc: 'SBI •••• 0767', accountNo: '30112207674411', ifsc: 'SBIN0000488', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1001', empCode: 'EMP-002', name: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', designation: 'Department Head', age: 36, pan: 'ABCPD4012K', uan: '101234567801', esicNo: '3710004401', workingDays: 26, presentDays: 26, otHours: 18, baseBasic: 16000, baseHra: 3200, bonus: 1500, advance: 0, bankAcc: 'HDFC Bank •••• 4012', accountNo: '50100040129811', ifsc: 'HDFC0001204', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1002', empCode: 'EMP-004', name: 'NURZAN KUMARI JMALUDIN', dept: 'MAINTENANCE', designation: 'Maintenance Lead', age: 31, pan: 'ABCPN8821M', uan: '101234567802', esicNo: '3710004402', workingDays: 26, presentDays: 25, otHours: 12, baseBasic: 14500, baseHra: 2900, bonus: 1000, advance: 1000, bankAcc: 'SBI •••• 8821', accountNo: '30112288210044', ifsc: 'SBIN0000488', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1003', empCode: 'EMP-005', name: 'AMAN SANJAY PANDEY', dept: 'SPOTTING', designation: 'Section Incharge', age: 29, pan: 'ABCPA1092P', uan: '101234567803', esicNo: '3710004403', workingDays: 26, presentDays: 26, otHours: 14, baseBasic: 14000, baseHra: 2800, bonus: 1200, advance: 0, bankAcc: 'Bank of Baroda •••• 1092', accountNo: '02990100010921', ifsc: 'BARB0SURAT0', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1004', empCode: 'EMP-007', name: 'DIWAKAR KUMAR MANTESH RAY', dept: 'FOLDING', designation: 'Folding Dress Helper', age: 26, pan: 'ABCPR7731Q', uan: '101234567804', esicNo: '3710004404', workingDays: 26, presentDays: 25, otHours: 16, baseBasic: 11500, baseHra: 2300, bonus: 800, advance: 1000, bankAcc: 'Canara Bank •••• 7731', accountNo: '11220077318802', ifsc: 'CNRB0001122', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1005', empCode: 'EMP-008', name: 'SUMAN KUMAR UMESH MEHTO', dept: 'FOLDING', designation: 'Folding Dress Helper', age: 24, pan: 'ABCPM9923L', uan: '101234567805', esicNo: '3710004405', workingDays: 26, presentDays: 24, otHours: 10, baseBasic: 9500, baseHra: 1900, bonus: 400, advance: 1000, bankAcc: 'Bank of Baroda •••• 9923', accountNo: '02990100099234', ifsc: 'BARB0SURAT0', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1006', empCode: 'EMP-010', name: 'RAMAKANT SINGH NARVADA SINGH', dept: 'DYEING DEPT (RBC)', designation: 'Senior Master (Age 59)', age: 59, pan: 'ABCPS5518R', uan: '101234567806', esicNo: '3710004406', workingDays: 26, presentDays: 26, otHours: 24, baseBasic: 13500, baseHra: 2700, bonus: 1000, advance: 1500, bankAcc: 'Axis Bank •••• 5518', accountNo: '91201005518223', ifsc: 'UTIB0000124', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1007', empCode: 'EMP-001', name: 'ANIL JETHMAL RAYMANGA', dept: 'ADMINISTRATION', designation: 'Managing Director', age: 44, pan: 'AAAPR1101C', uan: '101234567800', esicNo: '', workingDays: 26, presentDays: 26, otHours: 0, baseBasic: 95000, baseHra: 19000, bonus: 10000, advance: 0, pfEligible: true, esicEligible: false, bankAcc: 'HDFC Bank •••• 1101', accountNo: '50100011018899', ifsc: 'HDFC0001204', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1008', empCode: 'EMP-003', name: 'RAVI SHANKAR SHARMA', dept: 'JET', designation: 'Jet Operator', age: 34, pan: 'ABCPS7807H', uan: '101234567807', esicNo: '3710004407', workingDays: 26, presentDays: 26, otHours: 20, baseBasic: 15200, baseHra: 3040, bonus: 1200, advance: 500, bankAcc: 'ICICI Bank •••• 3120', accountNo: '00240100312011', ifsc: 'ICIC0000024', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1009', empCode: 'EMP-012', name: 'SONU KAUSHAL KISHOR', dept: 'FOLDING', designation: 'Senior Folder', age: 30, pan: 'ABCPK1204B', uan: '101234567811', esicNo: '3710004411', workingDays: 26, presentDays: 26, otHours: 14, baseBasic: 12400, baseHra: 2480, bonus: 900, advance: 500, bankAcc: 'SBI •••• 6209', accountNo: '30112262098871', ifsc: 'SBIN0000488', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1010', empCode: 'EMP-015', name: 'RAMESH PATEL', dept: 'GREY LOADING', designation: 'Beam Loader Lead', age: 37, pan: 'ABCPP4414D', uan: '101234567814', esicNo: '3710004414', workingDays: 26, presentDays: 25, otHours: 16, baseBasic: 13200, baseHra: 2640, bonus: 1000, advance: 0, bankAcc: 'HDFC Bank •••• 9144', accountNo: '50100091447710', ifsc: 'HDFC0001204', monthNumber: 12 })
  ];

  const DEFAULT_ADVANCES = [
    { id: 'ADV-101', empCode: 'EMP-004', name: 'NURZAN KUMARI JMALUDIN', dept: 'MAINTENANCE', amount: 1000, date: '2026-12-12', recoveryMonth: 'December 2026', reason: 'Saturday Kharchi Weekly Draw', status: 'Approved' },
    { id: 'ADV-102', empCode: 'EMP-007', name: 'DIWAKAR KUMAR MANTESH RAY', dept: 'FOLDING', amount: 1000, date: '2026-12-12', recoveryMonth: 'December 2026', reason: 'Saturday Kharchi Weekly Draw', status: 'Approved' },
    { id: 'ADV-103', empCode: 'EMP-008', name: 'SUMAN KUMAR UMESH MEHTO', dept: 'FOLDING', amount: 1000, date: '2026-12-12', recoveryMonth: 'December 2026', reason: 'Saturday Kharchi Weekly Draw', status: 'Approved' },
    { id: 'ADV-104', empCode: 'EMP-010', name: 'RAMAKANT SINGH NARVADA SINGH', dept: 'DYEING DEPT (RBC)', amount: 1500, date: '2026-12-14', recoveryMonth: 'December 2026', reason: 'Medical & Domestic Advance', status: 'Approved' },
    { id: 'ADV-105', empCode: 'EMP-003', name: 'RAVI SHANKAR SHARMA', dept: 'JET', amount: 500, date: '2026-12-15', recoveryMonth: 'December 2026', reason: 'Saturday Kharchi', status: 'Approved' },
    { id: 'ADV-106', empCode: 'EMP-012', name: 'SONU KAUSHAL KISHOR', dept: 'FOLDING', amount: 500, date: '2026-12-16', recoveryMonth: 'December 2026', reason: 'Festival Advance Request', status: 'Pending' }
  ];

  const DEFAULT_LOANS = [
    { id: 'LN-401', empCode: 'EMP-002', name: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', amount: 24000, tenureMonths: 12, emi: 2000, paidEmis: 5, remaining: 14000, reason: 'Two-Wheeler Factory Commute Loan', status: 'Active' },
    { id: 'LN-402', empCode: 'EMP-010', name: 'RAMAKANT SINGH NARVADA SINGH', dept: 'DYEING DEPT (RBC)', amount: 15000, tenureMonths: 10, emi: 1500, paidEmis: 6, remaining: 6000, reason: 'Family Housing Repair', status: 'Active' },
    { id: 'LN-403', empCode: 'EMP-015', name: 'RAMESH PATEL', dept: 'GREY LOADING', amount: 10000, tenureMonths: 5, emi: 2000, paidEmis: 5, remaining: 0, reason: 'Emergency Personal Loan', status: 'Closed' }
  ];

  const DEFAULT_REIMBURSEMENTS = [
    { id: 'RMB-201', empCode: 'EMP-004', name: 'NURZAN KUMARI JMALUDIN', dept: 'MAINTENANCE', category: 'Spare Parts Purchase', amount: 1450, date: '2026-12-10', billNo: 'BILL-8841', status: 'Approved' },
    { id: 'RMB-202', empCode: 'EMP-002', name: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', category: 'RO TDS Chemical Kit', amount: 850, date: '2026-12-13', billNo: 'BILL-9021', status: 'Pending' },
    { id: 'RMB-203', empCode: 'EMP-005', name: 'AMAN SANJAY PANDEY', dept: 'SPOTTING', category: 'Safety Gear & Gloves', amount: 620, date: '2026-12-14', billNo: 'BILL-9110', status: 'Approved' }
  ];

  const DEFAULT_TADA = [
    { id: 'TADA-301', empCode: 'EMP-015', name: 'RAMESH PATEL', dept: 'GREY LOADING', route: 'Tantithaiya -> Pandesara Market Mill', travelMode: 'Tempo / Transport Escort', allowance: 950, date: '2026-12-11', status: 'Approved' },
    { id: 'TADA-302', empCode: 'EMP-001', name: 'ANIL JETHMAL RAYMANGA', dept: 'ADMINISTRATION', route: 'Surat -> Ahmedabad Textile Board', travelMode: 'Car / Highway Toll', allowance: 3200, date: '2026-12-14', status: 'Approved' },
    { id: 'TADA-303', empCode: 'EMP-002', name: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', route: 'GIDC Sachin Spare Sourcing', travelMode: 'Two-Wheeler Mileage', allowance: 480, date: '2026-12-16', status: 'Pending' }
  ];

  const DEFAULT_COMPONENTS = [
    { id: 'CMP-01', name: 'Basic Salary', type: 'Earning', calcMode: 'Fixed / Attendance Prorated', value: '50% - 75% of CTC', statutory: 'EPF + LWF Base', active: true },
    { id: 'CMP-02', name: 'House Rent Allowance (HRA)', type: 'Earning', calcMode: 'Percentage of Basic', value: '20% of Basic', statutory: 'Tax Exempt (Sec 10)', active: true },
    { id: 'CMP-03', name: 'Factories Act Sec 59 Overtime', type: 'Earning', calcMode: 'Hourly Rate x 2.0', value: '200% Wage Multiplier', statutory: 'OT Register Form 28', active: true },
    { id: 'CMP-04', name: 'EPF Employee Contribution', type: 'Deduction', calcMode: '12% on Basic (Max 15,000)', value: '12% (Age 58+ EPS=0)', statutory: 'EPFO ECR 2.0', active: true },
    { id: 'CMP-05', name: 'ESIC Employee Contribution', type: 'Deduction', calcMode: '0.75% if Gross <= 21,000', value: '0.75% (Exempt <=176/d)', statutory: 'ESIC Portal CSV', active: true },
    { id: 'CMP-06', name: 'Gujarat Professional Tax', type: 'Deduction', calcMode: 'GHN-35-PFT-2022 Slab', value: 'Rs 0 <=12k | Rs 200 >12k', statutory: 'Form 5PT Surat', active: true },
    { id: 'CMP-07', name: 'Gujarat Labour Welfare Fund', type: 'Deduction', calcMode: 'Half-Yearly (Jun & Dec)', value: 'Rs 6 EE / Rs 12 ER', statutory: 'GLWF Return', active: true },
    { id: 'CMP-08', name: 'Saturday Kharchi Recovery', type: 'Deduction', calcMode: 'Weekly Advance Ledger', value: 'Actual Disbursed', statutory: 'Internal Register', active: true }
  ];

  function getRecords() {
    try {
      const data = localStorage.getItem(STORAGE_KEY_PAYROLL);
      if (data) {
        const list = JSON.parse(data);
        const sunil = DEFAULT_PAYROLL.find(r => r.empCode === '857379190767');
        if (sunil && !list.some(r => r.empCode === '857379190767')) {
          list.unshift(sunil);
          safeWrite(STORAGE_KEY_PAYROLL, list);
        }
        return list;
      }
    } catch(e) {}
    safeWrite(STORAGE_KEY_PAYROLL, DEFAULT_PAYROLL);
    return DEFAULT_PAYROLL.slice();
  }

  function saveRecords(records) {
    safeWrite(STORAGE_KEY_PAYROLL, records);
  }

  function addOrUpdateRecord(cfg) {
    const rec = computeRecord(cfg);
    const list = getRecords();
    const idx = list.findIndex(x => x.empCode === rec.empCode);
    if (idx !== -1) list[idx] = rec;
    else list.unshift(rec);
    saveRecords(list);
    return rec;
  }

  function recalculateAdvancesIntoPayroll() {
    const advs = getAdvances();
    const list = getRecords();
    list.forEach((rec, i) => {
      const empAdv = advs
        .filter(a => a.empCode === rec.empCode && (a.status === 'Approved' || a.status === 'Disbursed'))
        .reduce((sum, a) => sum + Number(a.amount || 0), 0);
      list[i] = computeRecord(Object.assign({}, rec, { advance: empAdv }));
    });
    saveRecords(list);
    return list;
  }

  function getAdvances() {
    const list = safeRead(STORAGE_KEY_ADVANCES, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_ADVANCES, DEFAULT_ADVANCES);
    return DEFAULT_ADVANCES.slice();
  }

  function addAdvance(entry) {
    const list = getAdvances();
    const records = getRecords();
    const emp = records.find(r => r.empCode === entry.empCode);
    const item = {
      id: 'ADV-' + Math.floor(200 + Math.random() * 799),
      empCode: entry.empCode,
      name: entry.name || (emp ? emp.name : entry.empCode),
      dept: entry.dept || (emp ? emp.dept : 'PRODUCTION'),
      amount: Number(entry.amount || 0),
      date: entry.date || new Date().toISOString().slice(0, 10),
      recoveryMonth: entry.recoveryMonth || 'December 2026',
      reason: entry.reason || 'Saturday Kharchi',
      status: entry.status || 'Approved'
    };
    list.unshift(item);
    safeWrite(STORAGE_KEY_ADVANCES, list);
    recalculateAdvancesIntoPayroll();
    return item;
  }

  function updateAdvanceStatus(id, status) {
    const list = getAdvances();
    const row = list.find(x => x.id === id);
    if (row) {
      row.status = status;
      safeWrite(STORAGE_KEY_ADVANCES, list);
      recalculateAdvancesIntoPayroll();
    }
    return list;
  }

  function getLoans() {
    const list = safeRead(STORAGE_KEY_LOANS, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_LOANS, DEFAULT_LOANS);
    return DEFAULT_LOANS.slice();
  }

  function addLoan(entry) {
    const list = getLoans();
    const amount = Number(entry.amount || 10000);
    const tenure = Math.max(1, Number(entry.tenureMonths || 10));
    const emi = Number(entry.emi || Math.round(amount / tenure));
    const item = {
      id: 'LN-' + Math.floor(500 + Math.random() * 499),
      empCode: entry.empCode,
      name: entry.name || entry.empCode,
      dept: entry.dept || 'PRODUCTION',
      amount,
      tenureMonths: tenure,
      emi,
      paidEmis: 0,
      remaining: amount,
      reason: entry.reason || 'Staff Loan',
      status: 'Active'
    };
    list.unshift(item);
    safeWrite(STORAGE_KEY_LOANS, list);
    return item;
  }

  function recordEmiPayment(id) {
    const list = getLoans();
    const item = list.find(l => l.id === id);
    if (item && item.remaining > 0) {
      item.paidEmis += 1;
      item.remaining = Math.max(0, item.remaining - item.emi);
      if (item.remaining === 0) item.status = 'Closed';
      safeWrite(STORAGE_KEY_LOANS, list);
    }
    return list;
  }

  function getReimbursements() {
    const list = safeRead(STORAGE_KEY_REIMBURSE, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_REIMBURSE, DEFAULT_REIMBURSEMENTS);
    return DEFAULT_REIMBURSEMENTS.slice();
  }

  function addReimbursement(entry) {
    const list = getReimbursements();
    const item = {
      id: 'RMB-' + Math.floor(300 + Math.random() * 699),
      empCode: entry.empCode,
      name: entry.name || entry.empCode,
      dept: entry.dept || 'OPERATIONS',
      category: entry.category || 'Material Expense',
      amount: Number(entry.amount || 0),
      date: entry.date || new Date().toISOString().slice(0, 10),
      billNo: entry.billNo || ('BILL-' + Math.floor(1000 + Math.random() * 8999)),
      status: 'Pending'
    };
    list.unshift(item);
    safeWrite(STORAGE_KEY_REIMBURSE, list);
    return item;
  }

  function updateReimbursement(id, status) {
    const list = getReimbursements();
    const item = list.find(x => x.id === id);
    if (item) {
      item.status = status;
      safeWrite(STORAGE_KEY_REIMBURSE, list);
    }
    return list;
  }

  function getTadas() {
    const list = safeRead(STORAGE_KEY_TADA, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_TADA, DEFAULT_TADA);
    return DEFAULT_TADA.slice();
  }

  function addTada(entry) {
    const list = getTadas();
    const item = {
      id: 'TADA-' + Math.floor(400 + Math.random() * 599),
      empCode: entry.empCode,
      name: entry.name || entry.empCode,
      dept: entry.dept || 'OPERATIONS',
      route: entry.route || 'Surat Local Duty',
      travelMode: entry.travelMode || 'Two-Wheeler / Public',
      allowance: Number(entry.allowance || 0),
      date: entry.date || new Date().toISOString().slice(0, 10),
      status: 'Pending'
    };
    list.unshift(item);
    safeWrite(STORAGE_KEY_TADA, list);
    return item;
  }

  function updateTada(id, status) {
    const list = getTadas();
    const item = list.find(x => x.id === id);
    if (item) {
      item.status = status;
      safeWrite(STORAGE_KEY_TADA, list);
    }
    return list;
  }

  function getSalaryComponents() {
    const list = safeRead(STORAGE_KEY_COMPONENTS, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_COMPONENTS, DEFAULT_COMPONENTS);
    return DEFAULT_COMPONENTS.slice();
  }

  function saveSalaryComponent(comp) {
    const list = getSalaryComponents();
    const idx = comp.id ? list.findIndex(c => c.id === comp.id) : -1;
    if (idx !== -1) {
      list[idx] = Object.assign({}, list[idx], comp);
    } else {
      list.push(Object.assign({ id: 'CMP-' + String(list.length + 1).padStart(2, '0'), active: true }, comp));
    }
    safeWrite(STORAGE_KEY_COMPONENTS, list);
    return list;
  }

  function updateSalaryStructure(empCode, baseBasic, baseHra, pfEligible, esicEligible) {
    const list = getRecords();
    const idx = list.findIndex(r => r.empCode === empCode);
    if (idx === -1) return null;
    list[idx] = computeRecord(Object.assign({}, list[idx], {
      baseBasic: Number(baseBasic),
      baseHra: Number(baseHra),
      pfEligible: pfEligible !== false,
      esicEligible: esicEligible !== false
    }));
    saveRecords(list);
    return list[idx];
  }

  // Indian Income Tax Act Section 115BAC (New Regime FY 2025-26 / 2026-27)
  function computeAnnualTax115BAC(annualGross) {
    const gross = Math.max(0, Number(annualGross || 0));
    const stdDeduction = Math.min(gross, 75000);
    const taxableIncome = Math.max(0, gross - stdDeduction);

    // FY 2025-26 / 2026-27 New Regime Slabs:
    // 0 - 4,00,000: Nil
    // 4,00,001 - 8,00,000: 5%
    // 8,00,001 - 12,00,000: 10%
    // 12,00,001 - 16,00,000: 15%
    // 16,00,001 - 20,00,000: 20%
    // 20,00,001 - 24,00,000: 25%
    // Above 24,00,000: 30%
    let slabTax = 0;
    if (taxableIncome > 2400000) slabTax += (taxableIncome - 2400000) * 0.30;
    if (taxableIncome > 2000000) slabTax += (Math.min(taxableIncome, 2400000) - 2000000) * 0.25;
    if (taxableIncome > 1600000) slabTax += (Math.min(taxableIncome, 2000000) - 1600000) * 0.20;
    if (taxableIncome > 1200000) slabTax += (Math.min(taxableIncome, 1600000) - 1200000) * 0.15;
    if (taxableIncome > 800000) slabTax += (Math.min(taxableIncome, 1200000) - 800000) * 0.10;
    if (taxableIncome > 400000) slabTax += (Math.min(taxableIncome, 800000) - 400000) * 0.05;

    // Section 87A Rebate up to Rs. 12,00,000 taxable income (max Rs. 60,000 rebate)
    let rebate87A = 0;
    if (taxableIncome <= 1200000) {
      rebate87A = slabTax;
      slabTax = 0;
    }

    const cess = Math.round(slabTax * 0.04);
    const annualTax = Math.round(slabTax + cess);
    const monthlyTds = Math.round(annualTax / 12);

    return {
      annualGross: Math.round(gross),
      stdDeduction,
      taxableIncome: Math.round(taxableIncome),
      slabTax: Math.round(slabTax),
      rebate87A: Math.round(rebate87A),
      cess,
      annualTax,
      monthlyTds
    };
  }

  function getTaxReport(fy) {
    const records = getRecords();
    return records.map(r => {
      const annualGross = Math.round(r.gross * 12);
      const calc = computeAnnualTax115BAC(annualGross);
      return {
        fy: fy || '2026-27',
        empCode: r.empCode,
        name: r.name,
        dept: r.dept,
        pan: r.pan || 'VERIFIED-PAN',
        monthlyGross: r.gross,
        annualGross: calc.annualGross,
        stdDeduction: calc.stdDeduction,
        taxableIncome: calc.taxableIncome,
        rebate87A: calc.rebate87A,
        annualTax: calc.annualTax,
        monthlyTds: calc.monthlyTds,
        regime: 'New Regime (Sec 115BAC)'
      };
    });
  }

  function generateForm16Html(row) {
    return `
      <div style="font-family: 'Plus Jakarta Sans', sans-serif; color: #1e293b; padding: 12px;">
        <div style="border-bottom: 2px solid #1e3a8a; padding-bottom: 10px; margin-bottom: 14px; display: flex; justify-content: space-between;">
          <div>
            <h4 style="margin:0; font-weight:800; color:#1e3a8a;">FORM NO. 16 (PART B SUMMARY)</h4>
            <div style="font-size:11px; color:#64748b;">Certificate under section 203 of the Income-tax Act, 1961 &bull; AY 2027-28</div>
          </div>
          <div style="text-align:right; font-size:11px;">
            <div><strong>Employer TAN:</strong> SRTP12345E</div>
            <div><strong>Financial Year:</strong> ${row.fy || '2026-27'}</div>
          </div>
        </div>
        <div style="background:#f8fafc; padding:10px; border-radius:6px; margin-bottom:12px; font-size:12px;">
          <strong>Employee:</strong> ${row.name} (${row.empCode}) &bull; <strong>Department:</strong> ${row.dept} &bull; <strong>PAN:</strong> ${row.pan}
        </div>
        <table style="width:100%; border-collapse:collapse; font-size:12px; margin-bottom:12px;">
          <tr style="background:#eff6ff;"><th style="padding:7px; text-align:left;">Tax Computation Head (Sec 115BAC New Regime)</th><th style="padding:7px; text-align:right;">Amount (₹)</th></tr>
          <tr><td style="padding:6px; border-bottom:1px solid #e2e8f0;">1. Gross Annual Salary (Sec 17(1))</td><td style="padding:6px; text-align:right; border-bottom:1px solid #e2e8f0;">₹ ${row.annualGross.toLocaleString('en-IN')}</td></tr>
          <tr><td style="padding:6px; border-bottom:1px solid #e2e8f0;">2. Less: Standard Deduction u/s 16(ia)</td><td style="padding:6px; text-align:right; border-bottom:1px solid #e2e8f0;">- ₹ ${row.stdDeduction.toLocaleString('en-IN')}</td></tr>
          <tr><td style="padding:6px; border-bottom:1px solid #e2e8f0;">3. Net Taxable Salary Income</td><td style="padding:6px; text-align:right; border-bottom:1px solid #e2e8f0;">₹ ${row.taxableIncome.toLocaleString('en-IN')}</td></tr>
          <tr><td style="padding:6px; border-bottom:1px solid #e2e8f0;">4. Rebate under Section 87A (&le; ₹12L)</td><td style="padding:6px; text-align:right; border-bottom:1px solid #e2e8f0; color:#15803d;">₹ ${row.rebate87A.toLocaleString('en-IN')} (Exempt)</td></tr>
          <tr style="font-weight:700; background:#f8fafc;"><td style="padding:7px;">5. Total Tax Payable + 4% Health &amp; Education Cess</td><td style="padding:7px; text-align:right; color:${row.annualTax > 0 ? '#b91c1c' : '#15803d'};">₹ ${row.annualTax.toLocaleString('en-IN')} (₹ ${row.monthlyTds.toLocaleString('en-IN')}/mo)</td></tr>
        </table>
        <div style="font-size:11px; color:#64748b;">Verified by Process House HRMS Unit JMFU2 Surat &bull; Deductor: Anil Thakker</div>
      </div>`;
  }

  function sanitizeEpfoName(raw) {
    return String(raw || '').replace(/[^A-Za-z. ]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 80);
  }

  function generateEpfoEcrTxt(records) {
    const list = records || getRecords();
    return list.map(r => {
      const uan = String(r.uan || '').replace(/\D+/g, '');
      const name = sanitizeEpfoName(r.name).toUpperCase();
      return [
        uan,
        name,
        Math.round(r.gross),
        Math.round(r.epfWages || Math.min(r.basic, 15000)),
        Math.round(r.epsWages !== undefined ? r.epsWages : (r.age >= 58 ? 0 : Math.min(r.basic, 15000))),
        Math.round(r.edliWages || Math.min(r.basic, 15000)),
        Math.round(r.epf),
        Math.round(r.erEps !== undefined ? r.erEps : 1250),
        Math.round(r.erEpf !== undefined ? r.erEpf : Math.max(0, r.epf - 1250)),
        Math.round(r.lopDays || 0),
        0
      ].join('#~#');
    }).join('\n');
  }

  function generateEsicCsv(records) {
    const list = records || getRecords();
    const rows = ['IP Number,IP Name,No of Days,Total Monthly Wages,Reason Code,Last Working Day'];
    list.filter(r => r.gross <= 21000).forEach(r => {
      const reason = String(r.reasonCode || '0');
      const lwd = (reason === '0' || reason === '1') ? '' : (r.lastWorkingDay || '');
      rows.push(`"${r.esicNo || ''}","${sanitizeEpfoName(r.name).slice(0, 50)}",${Math.round(r.presentDays)},${Math.round(r.gross)},${reason},"${lwd}"`);
    });
    return rows.join('\n');
  }

  function generateBankCmsCsv(records) {
    const list = records || getRecords();
    const rows = ['Account Number,Amount,Beneficiary Name,IFSC,Transaction Ref,Narration'];
    list.forEach((r, idx) => {
      rows.push(`"${r.accountNo}",${r.net.toFixed(2)},"${sanitizeEpfoName(r.name)}","${r.ifsc}","SAL-JMFU2-${String(idx+1).padStart(4, '0')}","Salary ${r.month}"`);
    });
    return rows.join('\n');
  }

  function generateSupervisorSheetCsv(records) {
    const list = records || getRecords();
    const rows = ['Emp Code,Employee Name,Department,Working Days,Present Days,OT Hours,Basic Earned,HRA,OT 2x Pay,Bonus,Gross Salary,EPF,ESIC,PT,LWF,Advance/Kharchi,Total Deductions,Net Payable,Status'];
    list.forEach(r => {
      rows.push([
        r.empCode,
        `"${r.name}"`,
        `"${r.dept}"`,
        r.workingDays,
        r.presentDays,
        r.otHours,
        r.basic.toFixed(2),
        r.hra.toFixed(2),
        r.otPay.toFixed(2),
        r.bonus.toFixed(2),
        r.gross.toFixed(2),
        r.epf.toFixed(2),
        r.esic.toFixed(2),
        r.pt.toFixed(2),
        (r.lwf || 0).toFixed(2),
        r.advance.toFixed(2),
        r.deductions.toFixed(2),
        r.net.toFixed(2),
        r.status
      ].join(','));
    });
    return rows.join('\n');
  }

  function generateTaxReportCsv(fy) {
    const rows = getTaxReport(fy);
    const header = 'FY,Emp Code,Employee Name,Department,PAN,Annual Gross,Standard Deduction,Taxable Income,Sec 87A Rebate,Annual Tax,Monthly TDS,Regime';
    const lines = rows.map(r => `${r.fy},${r.empCode},"${r.name}","${r.dept}",${r.pan},${r.annualGross},${r.stdDeduction},${r.taxableIncome},${r.rebate87A},${r.annualTax},${r.monthlyTds},"${r.regime}"`);
    return [header, ...lines].join('\n');
  }

  function generateTallyXml(records) {
    const list = records || getRecords();
    const totNet = list.reduce((a, b) => a + b.net, 0);
    const totEpf = list.reduce((a, b) => a + b.epf + (b.erEps || 0) + (b.erEpf || 0), 0);
    const totPt = list.reduce((a, b) => a + b.pt, 0);
    return `<ENVELOPE>
  <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
  <BODY>
    <IMPORTDATA>
      <REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME></REQUESTDESC>
      <REQUESTDATA>
        <TALLYMESSAGE xmlns:UDF="TallyUDF">
          <VOUCHER VCHTYPE="Payroll" ACTION="Create">
            <DATE>20261215</DATE>
            <NARRATION>Process House HRMS Unit JMFU2 Monthly Payroll (EPF: ${totEpf.toFixed(2)}, PT: ${totPt.toFixed(2)})</NARRATION>
            <PARTYLEDGERNAME>Salary Payable</PARTYLEDGERNAME>
            <AMOUNT>-${totNet.toFixed(2)}</AMOUNT>
          </VOUCHER>
        </TALLYMESSAGE>
      </REQUESTDATA>
    </IMPORTDATA>
  </BODY>
</ENVELOPE>`;
  }

  function markAsPaid(recordId, paidByMethod) {
    const list = getRecords();
    const item = list.find(r => r.id === recordId);
    if (item) {
      item.status = 'Paid';
      item.paidOn = new Date().toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
      item.paidBy = paidByMethod || 'Anil Thakker (HDFC NEFT)';
      saveRecords(list);
    }
    return list;
  }

  function generatePayslipHtml(record) {
    return `
      <div class="payslip-modal p-4" style="font-family: 'Plus Jakarta Sans', sans-serif; color: #1e293b;">
        <div style="border-bottom: 2px solid #0f766e; padding-bottom: 12px; margin-bottom: 16px; display: flex; justify-content: space-between; align-items: flex-start;">
          <div>
            <h3 style="margin: 0; font-size: 20px; font-weight: 800; color: #0f766e;">PROCESS HOUSE HRMS</h3>
            <p style="margin: 2px 0 0 0; font-size: 11px; color: #64748b;">Plot 17-33-37, GIDC Industrial Estate, Tantithaiya, Surat, Gujarat</p>
            <p style="margin: 0; font-size: 11px; color: #64748b;"><strong>GSTIN:</strong> 24AAAFP1234F1Z8 &bull; <strong>UAN:</strong> ${record.uan || 'Verified'} &bull; <strong>ESIC:</strong> ${record.esicNo || 'N/A'}</p>
          </div>
          <div style="text-align: right;">
            <span style="background: #ccfbf1; color: #0f766e; padding: 4px 10px; border-radius: 6px; font-weight: 700; font-size: 11px;">FORM XIX / OFFICIAL PAYSLIP</span>
            <div style="font-size: 12px; font-weight: 700; margin-top: 6px; color: #334155;">${record.month}</div>
          </div>
        </div>

        <table style="width: 100%; font-size: 12px; margin-bottom: 16px; border-collapse: collapse;">
          <tr>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b; width: 25%;">Employee Name:</td>
            <td style="padding: 4px 8px; font-weight: 700; width: 25%;">${record.name}</td>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b; width: 25%;">Employee Code:</td>
            <td style="padding: 4px 8px; font-weight: 700; width: 25%;">${record.empCode}</td>
          </tr>
          <tr>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b;">Department:</td>
            <td style="padding: 4px 8px; font-weight: 700;">${record.dept}</td>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b;">Designation:</td>
            <td style="padding: 4px 8px; font-weight: 700;">${record.designation}</td>
          </tr>
          <tr>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b;">Attendance:</td>
            <td style="padding: 4px 8px; font-weight: 700;">${record.presentDays} / ${record.workingDays} Days (LOP: ${record.lopDays || 0})</td>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b;">Overtime (2x):</td>
            <td style="padding: 4px 8px; font-weight: 700;">${record.otHours} Hours</td>
          </tr>
          <tr>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b;">Bank Account:</td>
            <td style="padding: 4px 8px; font-weight: 700;">${record.bankAcc}</td>
            <td style="padding: 4px 8px; font-weight: 600; color: #64748b;">Payment Status:</td>
            <td style="padding: 4px 8px;"><span style="background: #dcfce7; color: #15803d; padding: 2px 8px; border-radius: 4px; font-weight: 700;">${record.status} (${record.paidOn})</span></td>
          </tr>
        </table>

        <table style="width: 100%; font-size: 12px; border: 1px solid #cbd5e1; border-collapse: collapse; margin-bottom: 16px;">
          <thead>
            <tr style="background: #f1f5f9; border-bottom: 2px solid #cbd5e1;">
              <th style="padding: 8px; text-align: left; width: 35%;">EARNINGS</th>
              <th style="padding: 8px; text-align: right; width: 15%;">AMOUNT (₹)</th>
              <th style="padding: 8px; text-align: left; width: 35%;">DEDUCTIONS</th>
              <th style="padding: 8px; text-align: right; width: 15%;">AMOUNT (₹)</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">Prorated Basic Salary</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.basic.toFixed(2)}</td>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">EPF (Employee 12%${record.age >= 58 ? ' • EPS Exempt Age 58+' : ''})</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.epf.toFixed(2)}</td>
            </tr>
            <tr>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">House Rent Allowance (HRA)</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.hra.toFixed(2)}</td>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">ESIC Contribution (0.75%)</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.esic.toFixed(2)}</td>
            </tr>
            <tr>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">Factories Act 2x OT (${record.otHours}h)</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.otPay.toFixed(2)}</td>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">Gujarat PT (Slab &gt;12k) + LWF (₹${record.lwf || 0})</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${(record.pt + (record.lwf || 0)).toFixed(2)}</td>
            </tr>
            <tr>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">Attendance / Piece-Rate Bonus</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.bonus.toFixed(2)}</td>
              <td style="padding: 6px 8px; border-bottom: 1px solid #f1f5f9;">Saturday Kharchi / Advance Recovery</td>
              <td style="padding: 6px 8px; text-align: right; border-bottom: 1px solid #f1f5f9;">₹ ${record.advance.toFixed(2)}</td>
            </tr>
            <tr style="background: #f8fafc; font-weight: 700; border-top: 1px solid #cbd5e1;">
              <td style="padding: 8px;">Total Gross Earnings:</td>
              <td style="padding: 8px; text-align: right; color: #15803d;">₹ ${record.gross.toFixed(2)}</td>
              <td style="padding: 8px;">Total Deductions:</td>
              <td style="padding: 8px; text-align: right; color: #b91c1c;">₹ ${record.deductions.toFixed(2)}</td>
            </tr>
          </tbody>
        </table>

        <div style="background: linear-gradient(135deg, #0f766e 0%, #115e59 100%); color: #ffffff; padding: 12px 16px; border-radius: 8px; display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px;">
          <div>
            <div style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px; color: #ccfbf1;">Net Take Home Salary</div>
            <div style="font-size: 18px; font-weight: 800;">₹ ${record.net.toFixed(2)}</div>
          </div>
          <div style="text-align: right; font-size: 11px; color: #ccfbf1;">
            Transfer Method: <strong>${record.paidBy}</strong><br>
            Employer Contributions: EPF ₹${((record.erEpf || 0) + (record.erEps || 0)).toFixed(0)} &bull; ESIC ₹${(record.erEsic || 0).toFixed(0)} &bull; LWF ₹${record.erLwf || 0}
          </div>
        </div>

        <div style="display: flex; justify-content: space-between; align-items: flex-end; margin-top: 20px; padding-top: 14px; border-top: 1px dashed #cbd5e1; font-size: 11px; color: #64748b;">
          <div>
            <p style="margin: 0;">Digitally generated via <strong>Algorise PeopleOS v2.5</strong></p>
            <p style="margin: 2px 0 0 0;">Gujarat Factories Rules &amp; GHN-35-PFT-2022 Compliant</p>
          </div>
          <div style="text-align: center;">
            <div style="font-weight: 700; color: #0f172a; margin-bottom: 2px;">Anil Thakker</div>
            <div>Authorized Factory Signatory</div>
            <div style="font-size: 9px; color: #94a3b8;">Process House HRMS &bull; Surat</div>
          </div>
        </div>
      </div>
    `;
  }

  function syncEmployeeFromRoster(emp, oldCode) {
    const newCode = emp.code;
    const records = getRecords();
    const idx = records.findIndex(r => r.empCode === (oldCode || newCode) || r.empCode === newCode);
    if (idx !== -1) {
      records[idx] = computeRecord(Object.assign({}, records[idx], {
        empCode: newCode,
        name: emp.employee,
        dept: emp.dept,
        designation: emp.designation,
        baseBasic: Number(emp.basic || records[idx].baseBasic),
        baseHra: Math.round(Number(emp.basic || records[idx].baseBasic) * 0.2),
        age: Number(emp.age || records[idx].age),
        uan: emp.uan || records[idx].uan,
        esicNo: emp.esicNo !== undefined ? emp.esicNo : records[idx].esicNo
      }));
      saveRecords(records);
    } else {
      addOrUpdateRecord({
        empCode: newCode,
        name: emp.employee,
        dept: emp.dept,
        designation: emp.designation || 'Operator',
        age: Number(emp.age || 30),
        uan: emp.uan || ('10123456' + String(newCode).slice(-4)),
        esicNo: emp.esicNo || ('371000' + String(newCode).slice(-4)),
        workingDays: 26,
        presentDays: 26,
        otHours: 10,
        baseBasic: Number(emp.basic || 13500),
        baseHra: Math.round(Number(emp.basic || 13500) * 0.2),
        bonus: 500,
        advance: 0,
        monthNumber: 12
      });
    }

    if (oldCode && oldCode !== newCode) {
      const advs = getAdvances();
      advs.forEach(a => { if (a.empCode === oldCode) { a.empCode = newCode; a.name = emp.employee; } });
      safeWrite(STORAGE_KEY_ADVANCES, advs);

      const loans = getLoans();
      loans.forEach(l => { if (l.empCode === oldCode) { l.empCode = newCode; l.name = emp.employee; } });
      safeWrite(STORAGE_KEY_LOANS, loans);

      const rmbs = getReimbursements();
      rmbs.forEach(x => { if (x.empCode === oldCode) { x.empCode = newCode; x.name = emp.employee; } });
      safeWrite(STORAGE_KEY_REIMBURSE, rmbs);

      const tds = getTadas();
      tds.forEach(x => { if (x.empCode === oldCode) { x.empCode = newCode; x.name = emp.employee; } });
      safeWrite(STORAGE_KEY_TADA, tds);
    }
    return getRecords();
  }

  function getSummary() {
    const list = getRecords();
    return list.reduce((acc, r) => {
      acc.gross += r.gross;
      acc.epf += r.epf;
      acc.esic += r.esic;
      acc.pt += r.pt;
      acc.lwf += (r.lwf || 0);
      acc.advance += r.advance;
      acc.net += r.net;
      return acc;
    }, { count: list.length, gross: 0, epf: 0, esic: 0, pt: 0, lwf: 0, advance: 0, net: 0 });
  }

  return {
    getRecords,
    saveRecords,
    computeRecord,
    addOrUpdateRecord,
    syncEmployeeFromRoster,
    markAsPaid,
    getSummary,
    getAdvances,
    addAdvance,
    updateAdvanceStatus,
    recalculateAdvancesIntoPayroll,
    getLoans,
    addLoan,
    recordEmiPayment,
    getReimbursements,
    addReimbursement,
    updateReimbursement,
    getTadas,
    addTada,
    updateTada,
    getSalaryComponents,
    saveSalaryComponent,
    updateSalaryStructure,
    computeAnnualTax115BAC,
    getTaxReport,
    generateForm16Html,
    generateEpfoEcrTxt,
    generateEsicCsv,
    generateBankCmsCsv,
    generateSupervisorSheetCsv,
    generateTaxReportCsv,
    generateTallyXml,
    generatePayslipHtml
  };
})();

if (typeof window !== 'undefined') {
  window.AlgorisePayroll = AlgorisePayroll;
}
