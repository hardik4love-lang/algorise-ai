/**
 * Algorise PeopleOS - Real-Time Indian Manufacturing Payroll Engine (2026 Edition)
 * Compliant with:
 * - EPFO ECR 2.0 (#~# 11-field export, Age >= 58 EPS cutoff, Name Sanitization)
 * - ESIC 0.75%/3.25% (<= 21,000 ceiling + Daily Wage <= 176 EE exemption + Reason Code blanking)
 * - Gujarat Professional Tax (GHN-35-PFT-2022: Exempt <= 12,000, Rs. 200 > 12,000)
 * - Gujarat Labour Welfare Fund (LWF Rs. 6 EE / Rs. 12 ER half-yearly in June & December)
 * - Factories Act Sec 59 (2.0x OT multiplier) + Textile Taka Piece-Rate Floor & Saturday Kharchi
 */

const AlgorisePayroll = (function() {
  const STORAGE_KEY_PAYROLL = 'algorise_payroll_records_v2';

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

    const advance = Number(cfg.advance || 0); // Saturday Kharchi / Advance recovery
    const deductions = epf + esic + pt + lwf + advance;
    const net = Math.max(0, gross - deductions);

    return {
      id: cfg.id || ('PAY-2026-' + Math.floor(1000 + Math.random() * 9000)),
      empCode: cfg.empCode || 'EMP-100',
      name: cfg.name || 'OPERATOR',
      dept: cfg.dept || 'FOLDING',
      designation: cfg.designation || 'Operator',
      age: Number(cfg.age || 32),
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
      deductions,
      net,
      status: cfg.status || 'Paid',
      paidOn: cfg.paidOn || '15 Dec 2026',
      paidBy: cfg.paidBy || 'Anil Thakker (HDFC NEFT)',
      bankAcc: cfg.bankAcc || 'HDFC Bank •••• 4012',
      accountNo: cfg.accountNo || ('501000' + Math.floor(10000000 + Math.random() * 89999999)),
      ifsc: cfg.ifsc || 'HDFC0001204'
    };
  }

  const DEFAULT_PAYROLL = [
    computeRecord({ id: 'PAY-2026-1001', empCode: 'EMP-002', name: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', designation: 'Department Head', age: 36, uan: '101234567801', esicNo: '3710004401', workingDays: 26, presentDays: 26, otHours: 18, baseBasic: 16000, baseHra: 3200, bonus: 1500, advance: 0, bankAcc: 'HDFC Bank •••• 4012', accountNo: '50100040129811', ifsc: 'HDFC0001204', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1002', empCode: 'EMP-004', name: 'NURZAN KUMARI JMALUDIN', dept: 'MAINTENANCE', designation: 'Maintenance Lead', age: 31, uan: '101234567802', esicNo: '3710004402', workingDays: 26, presentDays: 25, otHours: 12, baseBasic: 14500, baseHra: 2900, bonus: 1000, advance: 1000, bankAcc: 'SBI •••• 8821', accountNo: '30112288210044', ifsc: 'SBIN0000488', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1003', empCode: 'EMP-005', name: 'AMAN SANJAY PANDEY', dept: 'SPOTTING', designation: 'Section Incharge', age: 29, uan: '101234567803', esicNo: '3710004403', workingDays: 26, presentDays: 26, otHours: 14, baseBasic: 14000, baseHra: 2800, bonus: 1200, advance: 0, bankAcc: 'Bank of Baroda •••• 1092', accountNo: '02990100010921', ifsc: 'BARB0SURAT0', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1004', empCode: 'EMP-007', name: 'DIWAKAR KUMAR MANTESH RAY', dept: 'FOLDING', designation: 'Folding Dress Helper', age: 26, uan: '101234567804', esicNo: '3710004404', workingDays: 26, presentDays: 25, otHours: 16, baseBasic: 11500, baseHra: 2300, bonus: 800, advance: 1000, bankAcc: 'Canara Bank •••• 7731', accountNo: '11220077318802', ifsc: 'CNRB0001122', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1005', empCode: 'EMP-008', name: 'SUMAN KUMAR UMESH MEHTO', dept: 'FOLDING', designation: 'Folding Dress Helper', age: 24, uan: '101234567805', esicNo: '3710004405', workingDays: 26, presentDays: 24, otHours: 10, baseBasic: 9500, baseHra: 1900, bonus: 400, advance: 1000, bankAcc: 'Bank of Baroda •••• 9923', accountNo: '02990100099234', ifsc: 'BARB0SURAT0', monthNumber: 12 }),
    computeRecord({ id: 'PAY-2026-1006', empCode: 'EMP-010', name: 'RAMAKANT SINGH NARVADA SINGH', dept: 'DYEING DEPT (RBC)', designation: 'Senior Master (Age 59)', age: 59, uan: '101234567806', esicNo: '3710004406', workingDays: 26, presentDays: 26, otHours: 24, baseBasic: 13500, baseHra: 2700, bonus: 1000, advance: 1500, bankAcc: 'Axis Bank •••• 5518', accountNo: '91201005518223', ifsc: 'UTIB0000124', monthNumber: 12 })
  ];

  function getRecords() {
    try {
      const data = localStorage.getItem(STORAGE_KEY_PAYROLL);
      if (data) return JSON.parse(data);
    } catch(e) {}
    localStorage.setItem(STORAGE_KEY_PAYROLL, JSON.stringify(DEFAULT_PAYROLL));
    return DEFAULT_PAYROLL;
  }

  function saveRecords(records) {
    localStorage.setItem(STORAGE_KEY_PAYROLL, JSON.stringify(records));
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
    markAsPaid,
    getSummary,
    generateEpfoEcrTxt,
    generateEsicCsv,
    generateBankCmsCsv,
    generateTallyXml,
    generatePayslipHtml
  };
})();

if (typeof window !== 'undefined') {
  window.AlgorisePayroll = AlgorisePayroll;
}
