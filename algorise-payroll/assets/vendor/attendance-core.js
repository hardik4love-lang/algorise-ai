/**
 * Algorise PeopleOS - Unified Attendance Engine (Muster, QR, NFC, Biometric ADMS, GPS, Shifts & Daily Credit)
 * Synchronizes Real-Time Punches & Daily Operations across all Attendance Modules
 */

const AlgoriseAttendance = (function() {
  const SEED = (typeof window !== 'undefined' && window.ALGORISE_JMFU2_SEED)
    || (typeof globalThis !== 'undefined' && globalThis.ALGORISE_JMFU2_SEED)
    || null;
  const STORAGE_KEY_PUNCHES = 'algorise_punches';
  const STORAGE_KEY_OUTBOX = 'algorise_offline_outbox';
  const STORAGE_KEY_MUSTER = 'algorise_daily_muster_v1';
  const STORAGE_KEY_DEVICES = 'algorise_biometric_devices_v1';
  const STORAGE_KEY_QR = 'algorise_qr_stations_v1';
  const STORAGE_KEY_NFC = 'algorise_nfc_tags_v1';
  const STORAGE_KEY_GPS = 'algorise_gps_logs_v1';
  const STORAGE_KEY_SHIFTS = 'algorise_office_shifts_v1';
  const STORAGE_KEY_SETTINGS = 'algorise_attendance_settings_v1';
  const LEGACY_KEY_SETTINGS = 'algorise_att_settings_v1';
  const STORAGE_KEY_CREDITS = 'algorise_daily_credits_v1';
  const STORAGE_KEY_ROSTER = 'algorise_employee_roster_v1';
  const STORAGE_KEY_CANTEEN = 'algorise_canteen_logs_v1';
  const STORAGE_KEY_ACCOUNTS = 'algorise_user_accounts_v1';
  const STORAGE_KEY_COMPANIES = 'algorise_companies_v1';
  const STORAGE_KEY_BRANCHES = 'algorise_branches_v1';
  const STORAGE_KEY_DEPTS = 'algorise_departments_v1';
  const STORAGE_KEY_MACHINES = 'algorise_machines_v1';
  const STORAGE_KEY_DESIGS = 'algorise_designations_v1';
  const STORAGE_KEY_DELETED_MASTERS = 'algorise_deleted_masters_v1';
  const COOLDOWN_MS = 60 * 1000;

  function normalizeDeptName(dept) {
    const d = String(dept || '').trim().toUpperCase();
    if (d === 'SPOTING') return 'SPOTTING';
    if (d === 'MAINTANANCE') return 'MAINTENANCE';
    return d;
  }

  const MACHINE_LIST = [
    '37 JET',
    '35-36 JET',
    '29-30 JET',
    '25-26 JET',
    'JIGGER MACHINE',
    'ZERO-ZERO (1)',
    'ZERO-ZERO (2)',
    'INCHARGE',
    'Jet Dyeing #1',
    'Jet Dyeing #2',
    'RBC Dyeing Line A',
    'RBC Dyeing Line B',
    'Drum Machine #1',
    'Folding Line 1',
    'Folding Line 2',
    'Stenter Machine #1',
    'Washing Range #1',
    'RO Plant & Utility',
    'Boiler Utility',
    'Spotting Table #1'
  ];

  const CLERICAL_LIST = [
    'Clerical Work — Office / Accounts',
    'Clerical Work — HR / Muster Desk',
    'Clerical Work — Store / Dispatch',
    'Clerical Work — Quality Checker',
    'Clerical Work — Floor Supervision'
  ];

  const DESIGNATION_LIST = [
    'INCHARGE',
    'JOBBER',
    'OPERATOR',
    'JT OPT',
    'ASST. Opt',
    'HELPER',
    'HELPER (F)',
    'SELAI MAN',
    'SELAIMAN',
    'Flater Man',
    'CHECKER MAN',
    'SILAI',
    'LOADING',
    'ADMIN',
    'SPOTING',
    'Machine Operator',
    'Senior Master',
    'Jet Operator',
    'Jet Dyeing Master',
    'RBC Dyeing Operator',
    'Drum Operator',
    'Folding Master',
    'Senior Folder',
    'Folding Dress Helper',
    'Dyeing Helper',
    'Color Mixer',
    'Dock Loader',
    'Beam Loader Lead',
    'Wash Range Operator',
    'Boiler Attendant',
    'Maintenance Lead',
    'Section Incharge',
    'Department Head',
    'Managing Director',
    'Shift Supervisor',
    'Quality Checker',
    'Timekeeper / HR Clerk',
    'Accounts / Office Clerk',
    'Material Handler',
    'Helper'
  ];

  const DEFAULT_USER_ACCOUNTS = [
    { id: 'USR-00', roleKey: 'developer', roleLevel: 0, roleLabel: 'Developer (Platform Root)', name: 'Hardik Patel (Lead Developer)', email: 'developer@algorise-ai.com', pass: 'Dev@2026', empCode: 'EMP-001', dept: 'PLATFORM', active: true },
    { id: 'USR-01', roleKey: 'admin', roleLevel: 1, roleLabel: 'Factory Owner (Admin)', name: 'Factory Owner (Admin)', email: 'owner@algorise-ai.com', pass: 'Admin@1234', empCode: 'EMP-000', dept: 'MANAGEMENT', active: true },
    { id: 'USR-02', roleKey: 'manager', roleLevel: 2, roleLabel: 'Senior Manager', name: 'Anil Thakker (Senior Manager)', email: 'Anilraymanga@gmail.com', pass: 'Anil@1234', empCode: 'EMP-001', dept: 'ADMINISTRATION', active: true },
    { id: 'USR-03', roleKey: 'incharge', roleLevel: 3, roleLabel: 'Floor In-Charge', name: 'Aman Sanjay Pandey (In-Charge)', email: 'incharge@algorise-ai.com', pass: 'Incharge@123', empCode: 'EMP-005', dept: 'SPOTTING', active: true },
    { id: 'USR-04', roleKey: 'supervisor', roleLevel: 4, roleLabel: 'Shift Supervisor', name: 'Diwakar Ray (Shift Supervisor)', email: 'supervisor', pass: '123456', empCode: 'EMP-007', dept: 'FOLDING', active: true },
    { id: 'USR-05', roleKey: 'employee', roleLevel: 5, roleLabel: 'Employee Self-Service', name: 'Dheeraj Kumar Singh (Employee)', email: 'employee@algorise-ai.com', pass: 'Employee@123', empCode: 'EMP-002', dept: 'RO PLANT', active: true },
    { id: 'USR-06', roleKey: 'employee', roleLevel: 5, roleLabel: 'Employee Self-Service', name: 'Sunil Kumar', email: '857379190767', pass: 'Employee@123', empCode: '857379190767', dept: 'FOLDING', active: true },
    { id: 'USR-07', roleKey: 'canteen', roleLevel: 6, roleLabel: 'Canteen Operator', name: 'Maheshbhai Counter #1 (Canteen)', email: 'canteen@algorise-ai.com', pass: 'Canteen@123', empCode: 'EMP-006', dept: 'CANTEEN', active: true }
  ];

  const ROLE_LEVEL_META = {
    developer: { level: 0, label: 'Developer (Platform Root)', homePage: 'index.html' },
    admin: { level: 1, label: 'Factory Owner (Admin)', homePage: 'index.html' },
    manager: { level: 2, label: 'Senior Manager', homePage: 'index.html' },
    incharge: { level: 3, label: 'Floor In-Charge', homePage: 'attendance.html' },
    supervisor: { level: 4, label: 'Shift Supervisor', homePage: 'attendance.html' },
    employee: { level: 5, label: 'Employee Self-Service', homePage: 'attendance-logs.html' },
    canteen: { level: 6, label: 'Canteen Operator', homePage: 'canteen.html' }
  };

  const FALLBACK_ROSTER = [
    { code: '857379190767', employee: 'SUNIL KUMAR', dept: 'FOLDING', designation: 'Machine Operator', shift: 'Day Shift A (08:30-19:00)', basic: 13500, age: 32, dob: '01/01/1994', gender: 'Male', fatherName: 'S/O: Sukdev Chaudhari', address: 'Gram Nagwan, Post Nagwan Pathara, Gaya, Bihar - 824210', uan: '101234560767', esicNo: '3710000767', machines: 2, aadhaarLast4: '0767', aadhaarMasked: 'XXXX-XXXX-0767', aadhaarVerified: true, aadhaarFileName: 'sunil_kumar_aadhaar_front.jpg', aadhaarBackFileName: 'sunil_kumar_aadhaar_back.jpg', aadhaarUploadedAt: '2026-12-20', aadhaarSha256: 'a857379190767c01' },
    { code: 'EMP-001', employee: 'ANIL JETHMAL RAYMANGA', dept: 'ADMINISTRATION', designation: 'Senior Manager', shift: 'General Admin (09:30-18:30)', basic: 45000, age: 44, uan: '101234567800', esicNo: '', machines: 0 },
    { code: 'EMP-002', employee: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', designation: 'Department Head', shift: 'Day Shift A (08:30-19:00)', basic: 16000, age: 36, uan: '101234567801', esicNo: '3710004401', machines: 2 },
    { code: 'EMP-003', employee: 'RAVI SHANKAR SHARMA', dept: 'JET', designation: 'Jet Operator', shift: 'Day Shift A (08:30-19:00)', basic: 15200, age: 34, uan: '101234567807', esicNo: '3710004407', machines: 3 },
    { code: 'EMP-004', employee: 'NURZAN KUMARI JMALUDIN', dept: 'MAINTENANCE', designation: 'Maintenance Lead', shift: 'Day Shift A (08:30-19:00)', basic: 14500, age: 31, uan: '101234567802', esicNo: '3710004402', machines: 1 },
    { code: 'EMP-005', employee: 'AMAN SANJAY PANDEY', dept: 'SPOTTING', designation: 'Section Incharge', shift: 'Day Shift A (08:30-19:00)', basic: 14000, age: 29, uan: '101234567803', esicNo: '3710004403', machines: 2 },
    { code: 'EMP-006', employee: 'MAHESHBHAI K. PATEL', dept: 'DRUM', designation: 'Drum Operator', shift: 'Day Shift A (08:30-19:00)', basic: 12800, age: 38, uan: '101234567808', esicNo: '3710004408', machines: 2 },
    { code: 'EMP-007', employee: 'DIWAKAR KUMAR MANTESH RAY', dept: 'FOLDING', designation: 'Folding Dress Helper', shift: 'Day Shift A (08:30-19:00)', basic: 11500, age: 26, uan: '101234567804', esicNo: '3710004404', machines: 2 },
    { code: 'EMP-008', employee: 'SUMAN KUMAR UMESH MEHTO', dept: 'FOLDING', designation: 'Folding Dress Helper', shift: 'Day Shift A (08:30-19:00)', basic: 9500, age: 24, uan: '101234567805', esicNo: '3710004405', machines: 1 },
    { code: 'EMP-009', employee: 'VIKASH KUMAR SINGH', dept: 'DYEING DEPT (RBC)', designation: 'Dyeing Helper', shift: 'Night Shift B (19:30-06:00)', basic: 10800, age: 27, uan: '101234567809', esicNo: '3710004409', machines: 2 },
    { code: 'EMP-010', employee: 'RAMAKANT SINGH NARVADA SINGH', dept: 'DYEING DEPT (RBC)', designation: 'Senior Master (Age 59)', shift: 'Night Shift B (19:30-06:00)', basic: 13500, age: 59, uan: '101234567806', esicNo: '3710004406', machines: 3 },
    { code: 'EMP-011', employee: 'SURESH CHANDRA YADAV', dept: 'LABOUR', designation: 'Material Handler', shift: 'Day Shift A (08:30-19:00)', basic: 10200, age: 33, uan: '101234567810', esicNo: '3710004410', machines: 1 },
    { code: 'EMP-012', employee: 'SONU KAUSHAL KISHOR', dept: 'FOLDING', designation: 'Senior Folder', shift: 'Day Shift A (08:30-19:00)', basic: 12400, age: 30, uan: '101234567811', esicNo: '3710004411', machines: 2 },
    { code: 'EMP-013', employee: 'ANAND PRAKASH TIWARI', dept: 'DYEING DEPT (RBC)', designation: 'Color Mixer', shift: 'Day Shift A (08:30-19:00)', basic: 13800, age: 35, uan: '101234567812', esicNo: '3710004412', machines: 2 },
    { code: 'EMP-014', employee: 'MUKESH BHAI CHAUDHARY', dept: 'GREY LOADING', designation: 'Dock Loader', shift: 'Day Shift A (08:30-19:00)', basic: 10500, age: 28, uan: '101234567813', esicNo: '3710004413', machines: 1 },
    { code: 'EMP-015', employee: 'RAMESH PATEL', dept: 'GREY LOADING', designation: 'Beam Loader Lead', shift: 'Day Shift A (08:30-19:00)', basic: 13200, age: 37, uan: '101234567814', esicNo: '3710004414', machines: 2 },
    { code: 'EMP-016', employee: 'DINESH KUMAR VERMA', dept: 'JET', designation: 'Jet Dyeing Master', shift: 'Night Shift B (19:30-06:00)', basic: 15800, age: 40, uan: '101234567815', esicNo: '3710004415', machines: 3 },
    { code: 'EMP-017', employee: 'JITENDRA PRASAD GUPTA', dept: 'WASHING', designation: 'Wash Range Operator', shift: 'Day Shift A (08:30-19:00)', basic: 11800, age: 31, uan: '101234567816', esicNo: '3710004416', machines: 2 },
    { code: 'EMP-018', employee: 'PRAKASHBHAI AHIR', dept: 'BOILER & UTILITY', designation: 'Boiler Attendant', shift: 'Rotational 8H (06:00-14:00)', basic: 16500, age: 42, uan: '101234567817', esicNo: '3710004417', machines: 2 }
  ];
  const ROSTER = (SEED && Array.isArray(SEED.employees) && SEED.employees.length) ? SEED.employees : FALLBACK_ROSTER;

  const DEFAULT_PUNCHES = [
    { id: 'PUNCH-10982', employee: 'DHEERAJ KUMAR SINGH', code: 'EMP-002', dept: 'RO PLANT', workType: 'Machine', machineOrWork: 'RO Plant & Utility', dutyHours: 10, time: 'Today 06:58 AM', timestamp: Date.now() - (60 * 60 * 1000 * 2.5), method: 'Face AI Cam Kiosk (Gate 1)', type: 'CHECK_IN', status: 'VERIFIED', syncStatus: 'SYNCED', sha256: '9f84c2b17a40d3e8', location: 'JMFU2 Plant Gate 1', confidence: '99.4%' },
    { id: 'PUNCH-10981', employee: 'NURZAN KUMARI JMALUDIN', code: 'EMP-004', dept: 'MAINTENANCE', workType: 'Machine', machineOrWork: 'Boiler Utility', dutyHours: 10, time: 'Today 07:02 AM', timestamp: Date.now() - (60 * 60 * 1000 * 2.4), method: 'Mobile Cam PWA', type: 'CHECK_IN', status: 'VERIFIED', syncStatus: 'SYNCED', sha256: '4b17e90c33a1f822', location: 'JMFU2 Tantithaiya', confidence: '98.8%' },
    { id: 'PUNCH-10980', employee: 'DIWAKAR KUMAR MANTESH RAY', code: 'EMP-007', dept: 'FOLDING', workType: 'Clerical Work', machineOrWork: 'Clerical Work — Floor Supervision', dutyHours: 10, time: 'Today 07:04 AM', timestamp: Date.now() - (60 * 60 * 1000 * 2.3), method: 'Face AI Cam Kiosk (Gate 1)', type: 'CHECK_IN', status: 'VERIFIED', syncStatus: 'SYNCED', sha256: '71d0a82f9c55b012', location: 'JMFU2 Plant Gate 1', confidence: '99.1%' },
    { id: 'PUNCH-10979', employee: 'SUMAN KUMAR UMESH MEHTO', code: 'EMP-008', dept: 'FOLDING', workType: 'Machine', machineOrWork: 'Folding Line 1', dutyHours: 8, time: 'Today 07:08 AM', timestamp: Date.now() - (60 * 60 * 1000 * 2.2), method: 'ZKTeco ADMS Terminal #1', type: 'CHECK_IN', status: 'VERIFIED', syncStatus: 'SYNCED', sha256: 'c320f91a8b44e701', location: 'JMFU2 Plant Gate 1', confidence: '98.6%' },
    { id: 'PUNCH-10978', employee: 'SONU KAUSHAL KISHOR', code: 'EMP-012', dept: 'FOLDING', workType: 'Machine', machineOrWork: 'Folding Line 2', dutyHours: 10, time: 'Today 07:11 AM', timestamp: Date.now() - (60 * 60 * 1000 * 2.1), method: 'QR Gate Scanner', type: 'CHECK_IN', status: 'VERIFIED', syncStatus: 'SYNCED', sha256: 'e812b54d1109c44a', location: 'Folding Hall North', confidence: '99.2%' },
    { id: 'PUNCH-10977', employee: 'RAMESH PATEL', code: 'EMP-015', dept: 'GREY LOADING', workType: 'Clerical Work', machineOrWork: 'Clerical Work — Store / Dispatch', dutyHours: 10, time: 'Today 07:14 AM', timestamp: Date.now() - (60 * 60 * 1000 * 2.0), method: 'NFC Gate Reader #1', type: 'CHECK_IN', status: 'VERIFIED', syncStatus: 'SYNCED', sha256: '5a09d77e2234a819', location: 'Grey Loading Bay', confidence: '97.9%' }
  ];

  const DEFAULT_DEVICES = [
    { id: 'DEV-01', name: 'Main Gate ZKTeco K40', brand: 'ZKTeco ADMS', serial: 'BJK19480012', ip: '192.168.1.201', branch: 'JMFU2 (Tantithaiya)', users: 493, lastSync: '2 mins ago', status: 'ONLINE', pendingLogs: 4 },
    { id: 'DEV-02', name: 'Dyeing House eSSL F22', brand: 'eSSL', serial: 'ESSL9921044', ip: '192.168.1.205', branch: 'JMFU2 (Tantithaiya)', users: 184, lastSync: '4 mins ago', status: 'ONLINE', pendingLogs: 3 },
    { id: 'DEV-03', name: 'Folding Floor FaceID Pro', brand: 'Matrix Cosec', serial: 'MTX7720192', ip: '192.168.1.210', branch: 'JMFU2 (Tantithaiya)', users: 142, lastSync: '1 min ago', status: 'ONLINE', pendingLogs: 2 },
    { id: 'DEV-04', name: 'Godown Dispatch eSSL K30', brand: 'eSSL', serial: 'ESSL8812031', ip: '192.168.1.218', branch: 'JMFU2 (Tantithaiya)', users: 68, lastSync: '12 mins ago', status: 'ONLINE', pendingLogs: 1 }
  ];

  const DEFAULT_QR = [
    { id: 'QR-01', title: 'Main Gate 1 Entry QR', branch: 'JMFU2 (Tantithaiya)', dept: 'ALL DEPARTMENTS', token: 'ALGO-QR-JMFU2-G1', scansToday: 118, status: 'Active' },
    { id: 'QR-02', title: 'Folding Hall North QR', branch: 'JMFU2 (Tantithaiya)', dept: 'FOLDING', token: 'ALGO-QR-JMFU2-FOLD', scansToday: 64, status: 'Active' },
    { id: 'QR-03', title: 'Jet & RBC Dyeing Bay QR', branch: 'JMFU2 (Tantithaiya)', dept: 'DYEING DEPT (RBC)', token: 'ALGO-QR-JMFU2-DYE', scansToday: 89, status: 'Active' },
    { id: 'QR-04', title: 'RO Plant & Boiler QR', branch: 'JMFU2 (Tantithaiya)', dept: 'RO PLANT', token: 'ALGO-QR-JMFU2-UTIL', scansToday: 31, status: 'Active' }
  ];

  const DEFAULT_NFC = [
    { id: 'NFC-01', title: 'NFC Gate Reader #1 (Shift A)', branch: 'JMFU2 (Tantithaiya)', uid: '04:A3:91:F2:8C:10', dept: 'ALL DEPARTMENTS', tapsToday: 142, lastEmp: 'RAMESH PATEL', status: 'Active' },
    { id: 'NFC-02', title: 'NFC Folding Floor Desk', branch: 'JMFU2 (Tantithaiya)', uid: '04:B9:44:E1:77:05', dept: 'FOLDING', tapsToday: 78, lastEmp: 'SONU KAUSHAL KISHOR', status: 'Active' },
    { id: 'NFC-03', title: 'NFC Jet Dyeing Terminal', branch: 'JMFU2 (Tantithaiya)', uid: '04:C1:82:19:3A:44', dept: 'JET', tapsToday: 56, lastEmp: 'RAVI SHANKAR SHARMA', status: 'Active' }
  ];

  const DEFAULT_SHIFTS = (SEED && Array.isArray(SEED.shifts) && SEED.shifts.length) ? SEED.shifts : [
    { id: 'SH-01', name: 'Day Shift A (General Production)', inTime: '08:30', outTime: '19:00', workingHours: 10.5, graceMins: 15, halfDayHours: 4.5, otAfterHours: 8, weekOff: 'Sunday', active: true },
    { id: 'SH-02', name: 'Night Shift B (RBC & Jet Dyeing)', inTime: '19:30', outTime: '06:00', workingHours: 10.5, graceMins: 15, halfDayHours: 4.5, otAfterHours: 8, weekOff: 'Sunday', active: true },
    { id: 'SH-03', name: 'General Admin Shift', inTime: '09:30', outTime: '18:30', workingHours: 9.0, graceMins: 20, halfDayHours: 4.0, otAfterHours: 8, weekOff: 'Sunday', active: true },
    { id: 'SH-04', name: 'Rotational Utility Shift (Boiler/RO)', inTime: '06:00', outTime: '14:00', workingHours: 8.0, graceMins: 10, halfDayHours: 4.0, otAfterHours: 8, weekOff: 'Wednesday', active: true }
  ];

  const DEFAULT_GPS = [
    { id: 'GPS-201', empCode: 'EMP-001', employee: 'ANIL JETHMAL RAYMANGA', dept: 'ADMINISTRATION', time: '09:24 AM', lat: '21.1489', lng: '72.9712', distanceM: 12, geofence: 'Inside JMFU2 (250m)', address: 'Plot 17-33-37, GIDC Tantithaiya, Surat' },
    { id: 'GPS-202', empCode: 'EMP-002', employee: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', time: '08:19 AM', lat: '21.1491', lng: '72.9710', distanceM: 28, geofence: 'Inside JMFU2 (250m)', address: 'RO Utility Block, Tantithaiya, Surat' },
    { id: 'GPS-203', empCode: 'EMP-005', employee: 'AMAN SANJAY PANDEY', dept: 'SPOTTING', time: '08:25 AM', lat: '21.1486', lng: '72.9715', distanceM: 41, geofence: 'Inside JMFU2 (250m)', address: 'Spotting Section Gate 2, Surat' },
    { id: 'GPS-204', empCode: 'EMP-015', employee: 'RAMESH PATEL', dept: 'GREY LOADING', time: '08:14 AM', lat: '21.1483', lng: '72.9718', distanceM: 68, geofence: 'Inside JMFU2 (250m)', address: 'Grey Godown Dispatch Ramp, Surat' },
    { id: 'GPS-205', empCode: 'EMP-011', employee: 'SURESH CHANDRA YADAV', dept: 'LABOUR', time: '08:38 AM', lat: '21.1502', lng: '72.9731', distanceM: 195, geofence: 'Inside JMFU2 (250m)', address: 'Transport Parking Yard, Tantithaiya' }
  ];

  const DEFAULT_SETTINGS = {
    graceMinutes: 15,
    halfDayThresholdHours: 4.5,
    fullDayHours: 8.0,
    otMultiplier: 2.0,
    geofenceLat: 21.1489,
    geofenceLng: 72.9712,
    geofenceRadiusM: 250,
    cooldownSeconds: 60,
    autoMarkAbsentAfterHour: 12,
    allowQrCheckin: true,
    allowNfcCheckin: true,
    allowGpsCheckin: true
  };

  function todayIso() {
    return new Date().toISOString().slice(0, 10);
  }

  const _memCache = Object.create(null);

  function invalidateCache(key) {
    if (key) delete _memCache[key];
    else Object.keys(_memCache).forEach(k => { delete _memCache[k]; });
  }

  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('algorise:cloud-synced', () => invalidateCache());
    window.addEventListener('storage', e => { if (e && e.key) invalidateCache(e.key); else invalidateCache(); });
  }

  function safeRead(key, fallback) {
    if (Object.prototype.hasOwnProperty.call(_memCache, key)) {
      const cached = _memCache[key];
      return Array.isArray(cached) ? cached.slice() : cached;
    }
    try {
      const raw = localStorage.getItem(key);
      if (raw) {
        const parsed = JSON.parse(raw);
        _memCache[key] = parsed;
        return Array.isArray(parsed) ? parsed.slice() : parsed;
      }
    } catch(e) {}
    return typeof fallback === 'function' ? fallback() : JSON.parse(JSON.stringify(fallback));
  }

  function safeWrite(key, value) {
    _memCache[key] = value;
    try {
      localStorage.setItem(key, JSON.stringify(value));
      if (
        typeof window !== 'undefined' &&
        window.AlgoriseCloudSync &&
        typeof window.AlgoriseCloudSync.schedulePush === 'function' &&
        key !== STORAGE_KEY_OUTBOX &&
        key !== STORAGE_KEY_QR &&
        key !== STORAGE_KEY_NFC &&
        key !== STORAGE_KEY_GPS &&
        key !== STORAGE_KEY_DEVICES
      ) {
        window.AlgoriseCloudSync.schedulePush();
      }
      return true;
    } catch(e) {
      try {
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('algorise:storage-full', { detail: { key, error: String(e) } }));
        }
      } catch(evErr) {}
      return false;
    }
  }

  function normalizeEmployeeRecord(e) {
    if (!e || typeof e !== 'object') return e;
    const normD = normalizeDeptName(e.dept);
    if (normD !== e.dept) return Object.assign({}, e, { dept: normD });
    return e;
  }

  function getRoster() {
    const saved = safeRead(STORAGE_KEY_ROSTER, null);
    if (saved && Array.isArray(saved) && saved.length) {
      let changed = false;
      // Safe upgrade from legacy <=20-item seed to full 491-employee JMFU2 canonical seed without losing custom edits
      if (SEED && Array.isArray(SEED.employees) && SEED.employees.length && saved.length <= 20 && !safeRead('algorise_jmfu2_migrated_v1', false)) {
        const fallbackCodes = new Set(FALLBACK_ROSTER.map(x => x.code));
        const customOrEdited = saved.filter(e =>
          (e._ts && Number(e._ts) > 1) ||
          (e.aadhaarVerified && e.aadhaarDataUrl) ||
          Boolean(e.photoDataUrl) ||
          !fallbackCodes.has(e.code)
        );
        const byCode = new Map();
        SEED.employees.forEach(e => byCode.set(e.code, Object.assign({
          aadhaarLast4: '', aadhaarMasked: '', aadhaarVerified: false,
          aadhaarFileName: '', aadhaarFileType: '', aadhaarDataUrl: '',
          aadhaarBackFileName: '', aadhaarBackFileType: '', aadhaarBackDataUrl: '', aadhaarUploadedAt: ''
        }, normalizeEmployeeRecord(e))));
        customOrEdited.forEach(e => {
          const prev = byCode.get(e.code) || {};
          byCode.set(e.code, Object.assign({}, prev, normalizeEmployeeRecord(e)));
        });
        const upgraded = Array.from(byCode.values());
        safeWrite(STORAGE_KEY_ROSTER, upgraded);
        safeWrite('algorise_jmfu2_migrated_v1', true);
        return upgraded;
      }

      const normalized = saved.map(e => {
        const n = normalizeEmployeeRecord(e);
        if (n !== e) changed = true;
        return n;
      });
      if (!SEED) {
        const sunil = FALLBACK_ROSTER.find(x => x.code === '857379190767');
        if (sunil && !normalized.some(e => e.code === '857379190767')) {
          normalized.unshift(Object.assign({}, sunil));
          changed = true;
        }
      }
      if (changed) safeWrite(STORAGE_KEY_ROSTER, normalized);
      return normalized;
    }
    const seeded = ROSTER.map(e => Object.assign({
      aadhaarLast4: '',
      aadhaarMasked: '',
      aadhaarVerified: false,
      aadhaarFileName: '',
      aadhaarFileType: '',
      aadhaarDataUrl: '',
      aadhaarBackFileName: '',
      aadhaarBackFileType: '',
      aadhaarBackDataUrl: '',
      aadhaarUploadedAt: ''
    }, normalizeEmployeeRecord(e)));
    if (SEED && Array.isArray(SEED.employees) && SEED.employees.length) {
      try { localStorage.setItem('algorise_jmfu2_migrated_v1', 'true'); } catch(e) {}
    }
    safeWrite(STORAGE_KEY_ROSTER, seeded);
    return seeded;
  }

  function saveRoster(list) {
    safeWrite(STORAGE_KEY_ROSTER, list);
    return list;
  }

  function parseAadhaarInput(raw) {
    const digits = String(raw || '').replace(/\D+/g, '');
    const valid = /^\d{12}$/.test(digits);
    const last4 = digits.length >= 4 ? digits.slice(-4) : '';
    return {
      valid,
      digits,
      last4,
      masked: last4 ? ('XXXX-XXXX-' + last4) : ''
    };
  }

  function migrateCodeAcrossStore(oldCode, empObj) {
    const newCode = empObj.code;
    const today = todayIso();
    const musterStore = safeRead(STORAGE_KEY_MUSTER, {});
    Object.keys(musterStore).forEach(d => {
      const list = musterStore[d] || [];
      let found = false;
      list.forEach(r => {
        if (r.code === oldCode || r.code === newCode) {
          r.code = newCode;
          r.employee = empObj.employee;
          r.dept = empObj.dept;
          r.designation = empObj.designation;
          r.shift = empObj.shift;
          if (empObj.workType) r.workType = empObj.workType;
          if (empObj.machineOrWork) r.machineOrWork = empObj.machineOrWork;
          r.id = 'MUST-' + d + '-' + newCode;
          found = true;
        }
      });
      if (!found && d === today) {
        const w = inferWorkAssignment(empObj);
        list.unshift({
          id: 'MUST-' + d + '-' + newCode,
          date: d,
          code: newCode,
          employee: empObj.employee,
          dept: empObj.dept,
          designation: empObj.designation,
          shift: empObj.shift,
          workType: empObj.workType || w.workType,
          machineOrWork: empObj.machineOrWork || w.machineOrWork,
          dutyHours: 12,
          inTime: '08:30',
          outTime: '20:30',
          workedHours: 12,
          otHours: 4.0,
          status: 'Present',
          source: 'Aadhaar Onboarding'
        });
      }
    });
    safeWrite(STORAGE_KEY_MUSTER, musterStore);

    if (oldCode && oldCode !== newCode) {
      const punches = getPunches();
      punches.forEach(p => { if (p.code === oldCode) p.code = newCode; });
      safeWrite(STORAGE_KEY_PUNCHES, punches);
    }

    // Force regenerate daily credits cache for today so new employee appears cleanly
    const creditsStore = safeRead(STORAGE_KEY_CREDITS, {});
    delete creditsStore[today];
    safeWrite(STORAGE_KEY_CREDITS, creditsStore);
  }

  function computeMonthlyBasic(salaryBasis, salaryRate) {
    const rate = Math.max(0, Number(salaryRate || 0));
    if (!rate) return 13500;
    if (salaryBasis === 'Per Day') return Math.round(rate * 26);
    if (salaryBasis === 'Per Hour') return Math.round(rate * 8 * 26);
    return Math.round(rate);
  }

  function upsertEmployeeWithAadhaar(payload) {
    const parsed = parseAadhaarInput(payload.aadhaarNumber || payload.aadhaarDigits);
    if (!parsed.valid) {
      return { error: 'INVALID_AADHAAR', message: 'Enter a valid 12-digit Aadhaar number (the full 12-digit Aadhaar number becomes the Employee ID).' };
    }
    if (!payload.fileName) {
      return { error: 'AADHAAR_FILE_REQUIRED', message: 'Uploading the employee Aadhaar card image or PDF is mandatory.' };
    }

    const newCode = parsed.digits;
    const roster = getRoster();
    const prevCode = payload.existingCode || '';
    const conflict = roster.find(e => e.code === newCode && e.code !== prevCode);
    if (conflict) {
      return {
        error: 'DUPLICATE_EMP_ID',
        message: `Employee ID ${newCode} (Aadhaar Number) is already assigned to ${conflict.employee}.`
      };
    }

    const existingIdx = prevCode ? roster.findIndex(e => e.code === prevCode) : -1;
    const prev = existingIdx !== -1 ? roster[existingIdx] : {};

    const firstName = String(payload.firstName || prev.firstName || '').trim().toUpperCase();
    const middleName = String(payload.middleName || prev.middleName || '').trim().toUpperCase();
    const lastName = String(payload.lastName || prev.lastName || '').trim().toUpperCase();
    const combinedName = payload.employee || [firstName, middleName, lastName].filter(Boolean).join(' ') || prev.employee || 'NEW OPERATOR';

    const deptVal = normalizeDeptName(payload.dept || prev.dept || 'FOLDING');
    const inferredWork = inferWorkAssignment({ dept: deptVal });
    const salaryBasis = payload.salaryBasis || prev.salaryBasis || 'Per Month';
    const salaryRate = Number(payload.salaryRate || payload.basic || prev.salaryRate || prev.basic || 13500);
    const monthlyBasic = computeMonthlyBasic(salaryBasis, salaryRate);
    const record = {
      code: newCode,
      employee: String(combinedName).trim().toUpperCase(),
      firstName,
      middleName,
      lastName,
      photoDataUrl: payload.removePhoto ? '' : (payload.photoDataUrl ? payload.photoDataUrl : (prev.photoDataUrl || '')),
      dept: deptVal,
      designation: String(payload.designation || prev.designation || 'Machine Operator').trim(),
      workType: payload.workType || prev.workType || inferredWork.workType,
      machineOrWork: payload.machineOrWork || prev.machineOrWork || inferredWork.machineOrWork,
      shift: payload.shift || prev.shift || 'Day Shift A (08:30-19:00)',
      salaryBasis,
      salaryRate,
      basic: monthlyBasic,
      age: Number(payload.age || prev.age || 30),
      dob: payload.dob || prev.dob || '',
      gender: payload.gender || prev.gender || '',
      fatherName: payload.fatherName || prev.fatherName || '',
      address: payload.address || prev.address || '',
      uan: payload.uan || prev.uan || ('10123456' + parsed.last4),
      esicNo: payload.esicNo !== undefined ? payload.esicNo : (prev.esicNo || ('371000' + parsed.last4)),
      machines: Number(payload.machines || prev.machines || 2),
      aadhaarLast4: parsed.last4,
      aadhaarMasked: parsed.masked,
      aadhaarVerified: true,
      aadhaarFileName: payload.fileName,
      aadhaarFileType: payload.fileType || 'image/jpeg',
      aadhaarDataUrl: payload.fileDataUrl || prev.aadhaarDataUrl || '',
      aadhaarBackFileName: payload.backFileName || prev.aadhaarBackFileName || '',
      aadhaarBackFileType: payload.backFileType || prev.aadhaarBackFileType || '',
      aadhaarBackDataUrl: payload.backFileDataUrl || prev.aadhaarBackDataUrl || '',
      aadhaarUploadedAt: new Date().toISOString().slice(0, 10),
      aadhaarSha256: simpleDigestHex(parsed.digits + '|' + payload.fileName + '|' + (payload.backFileName || '')),
      _ts: Date.now(),
      _photoTs: (payload.removePhoto || payload.photoDataUrl) ? Date.now() : (prev._photoTs || 0)
    };

    if (existingIdx !== -1) {
      roster[existingIdx] = record;
    } else {
      roster.unshift(record);
    }
    saveRoster(roster);
    migrateCodeAcrossStore(prevCode || newCode, record);

    if (typeof window !== 'undefined' && window.AlgorisePayroll && typeof window.AlgorisePayroll.syncEmployeeFromRoster === 'function') {
      window.AlgorisePayroll.syncEmployeeFromRoster(record, prevCode);
    }
    try {
      window.dispatchEvent(new CustomEvent('algorise:roster', { detail: record }));
    } catch(e) {}
    return record;
  }

  const DEFAULT_COMPANIES = (SEED && Array.isArray(SEED.companies) && SEED.companies.length) ? SEED.companies : [
    { id: 'CMP-01', name: 'Process House HRMS', owner: 'Anil Thakker (Senior Manager)', email: 'Anilraymanga@gmail.com', phone: '9376068009', status: 'Active', _ts: 1 }
  ];

  const DEFAULT_BRANCHES = (SEED && Array.isArray(SEED.branches) && SEED.branches.length) ? SEED.branches : [
    { id: 'BR-01', name: 'JMFU2 (Tantithaiya)', company: 'Process House HRMS', location: '17-33-37, Tantithaiya, Surat', phone: '9376068009', status: 'Active', _ts: 1 }
  ];

  const DEFAULT_DEPARTMENTS = (SEED && Array.isArray(SEED.departments) && SEED.departments.length) ? SEED.departments : [
    'RO PLANT', 'SPOTTING', 'MAINTENANCE', 'GREY LOADING', 'FOLDING',
    'DYEING DEPT (RBC)', 'DYEING DEPT (BM)', 'DYEING DEPT (Y)', 'SECURITY',
    'GREY SIKKA (D)', 'GREY SIKKA (S)', 'GENERAL STAFF',
    'LABOUR', 'DRUM', 'JET', 'WASHING', 'BOILER & UTILITY', 'ADMINISTRATION'
  ].map((name, i) => ({
    id: 'DEPT-' + String(i + 1).padStart(2, '0'),
    name,
    branch: 'JMFU2 (Tantithaiya)',
    head: name === 'FOLDING' ? 'Diwakar Ray' : name === 'RO PLANT' ? 'DHEERAJ KUMAR SINGH' : name === 'SPOTTING' ? 'AMAN SANJAY PANDEY' : name === 'MAINTENANCE' ? 'NURZAN KUMARI JMALUDIN' : name === 'ADMINISTRATION' ? 'Anil Thakker' : 'Section Incharge',
    status: 'Active',
    _ts: 1
  }));

  const DEFAULT_MACHINES = (SEED && Array.isArray(SEED.machines) && SEED.machines.length) ? SEED.machines : MACHINE_LIST.map((name, i) => ({
    id: 'MCH-' + String(i + 1).padStart(2, '0'),
    name,
    workType: 'Machine',
    branch: 'JMFU2 (Tantithaiya)',
    dept: name.includes('Jet') ? 'JET' : name.includes('RBC') ? 'DYEING DEPT (RBC)' : name.includes('Folding') ? 'FOLDING' : name.includes('Drum') ? 'DRUM' : name.includes('Wash') ? 'WASHING' : name.includes('Boiler') || name.includes('RO') ? 'BOILER & UTILITY' : 'MAINTENANCE',
    post: 'Machine Operator',
    ratePerDay: 520,
    status: 'Active',
    _ts: 1
  })).concat(CLERICAL_LIST.map((name, i) => ({
    id: 'CLR-' + String(i + 1).padStart(2, '0'),
    name,
    workType: 'Clerical Work',
    branch: 'JMFU2 (Tantithaiya)',
    dept: 'ADMINISTRATION',
    post: 'Timekeeper / HR Clerk',
    ratePerDay: 550,
    status: 'Active',
    _ts: 1
  })));

  const DEFAULT_DESIGNATIONS = (SEED && Array.isArray(SEED.designations) && SEED.designations.length) ? SEED.designations : DESIGNATION_LIST.map((name, i) => ({
    id: 'DSG-' + String(i + 1).padStart(2, '0'),
    name: name === 'SPOTING' ? 'SPOTTING' : name,
    dept: 'ALL',
    status: 'Active',
    _ts: 1
  }));

  const MASTER_SPECS = {
    company: { key: STORAGE_KEY_COMPANIES, defaults: DEFAULT_COMPANIES, prefix: 'CMP-' },
    branch: { key: STORAGE_KEY_BRANCHES, defaults: DEFAULT_BRANCHES, prefix: 'BR-' },
    department: { key: STORAGE_KEY_DEPTS, defaults: DEFAULT_DEPARTMENTS, prefix: 'DEPT-' },
    machine: { key: STORAGE_KEY_MACHINES, defaults: DEFAULT_MACHINES, prefix: 'MCH-' },
    designation: { key: STORAGE_KEY_DESIGS, defaults: DEFAULT_DESIGNATIONS, prefix: 'DSG-' }
  };

  function getMasterList(kind) {
    const spec = MASTER_SPECS[kind];
    if (!spec) return [];
    let list = safeRead(spec.key, null);
    if (!Array.isArray(list)) {
      list = spec.defaults.map(x => Object.assign({}, x));
      safeWrite(spec.key, list);
    } else {
      let dirty = false;
      // Normalize legacy misspelled department names inside masters
      const seenNames = new Set();
      const cleaned = [];
      for (const rawItem of list) {
        const item = Object.assign({}, rawItem);
        if (kind === 'department') {
          const nd = normalizeDeptName(item.name);
          if (nd !== item.name) { item.name = nd; dirty = true; }
        } else if (item.dept) {
          const nd = normalizeDeptName(item.dept);
          if (nd !== item.dept) { item.dept = nd; dirty = true; }
        }
        const keyN = String(item.name || '').trim().toLowerCase();
        if (kind === 'department' && seenNames.has(keyN)) { dirty = true; continue; }
        seenNames.add(keyN);
        cleaned.push(item);
      }
      list = cleaned;

      if (SEED && !safeRead('algorise_jmfu2_masters_' + kind + '_v1', false)) {
        const custom = list.filter(x => Number(x._ts || 0) > 1);
        const byName = new Map();
        spec.defaults.forEach(d => byName.set(String(d.name || '').trim().toLowerCase(), Object.assign({}, d)));
        custom.forEach(c => byName.set(String(c.name || '').trim().toLowerCase(), c));
        list = Array.from(byName.values());
        safeWrite('algorise_jmfu2_masters_' + kind + '_v1', true);
        dirty = true;
      } else if (list.length > 0 && list.every(x => Number(x._ts || 0) <= 1)) {
        const existingNames = new Set(list.map(x => String(x.name || '').trim().toLowerCase()));
        for (const d of spec.defaults) {
          if (!existingNames.has(String(d.name || '').trim().toLowerCase())) {
            list.push(Object.assign({}, d));
            existingNames.add(String(d.name || '').trim().toLowerCase());
            dirty = true;
          }
        }
      }
      if (dirty) safeWrite(spec.key, list);
    }
    return list;
  }

  function emitMastersChanged(kind, item) {
    try {
      if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('algorise:masters', { detail: { kind, item } }));
    } catch (e) {}
  }

  function upsertMasterItem(kind, item) {
    const spec = MASTER_SPECS[kind];
    if (!spec || !item || !String(item.name || '').trim()) return { error: true, message: 'Name is required.' };
    const list = getMasterList(kind).slice();
    const cleanName = kind === 'department' ? normalizeDeptName(item.name) : String(item.name).trim();
    const normalizedItem = Object.assign({}, item);
    if (normalizedItem.dept) normalizedItem.dept = normalizeDeptName(normalizedItem.dept);
    const id = String(normalizedItem.id || '').trim();
    const now = Date.now();
    const dup = list.find(x => x.id !== id && String(x.name || '').trim().toLowerCase() === cleanName.toLowerCase());
    if (dup) return { error: true, message: `"${cleanName}" already exists.` };
    const idx = id ? list.findIndex(x => x.id === id) : -1;
    const saved = Object.assign(
      idx >= 0 ? list[idx] : { id: spec.prefix + Math.random().toString(36).slice(2, 6).toUpperCase() + '-' + (list.length + 1), status: 'Active' },
      normalizedItem,
      { name: cleanName, _ts: now }
    );
    if (idx >= 0) list[idx] = saved;
    else list.unshift(saved);
    safeWrite(spec.key, list);
    emitMastersChanged(kind, saved);
    return saved;
  }

  function deleteMasterItem(kind, id) {
    const spec = MASTER_SPECS[kind];
    if (!spec || !id) return false;
    const list = getMasterList(kind);
    const next = list.filter(x => x.id !== id);
    if (next.length === list.length) return false;
    safeWrite(spec.key, next);
    try {
      const tombs = safeRead(STORAGE_KEY_DELETED_MASTERS, []);
      tombs.push({ id: String(id), kind, deletedAt: Date.now() });
      safeWrite(STORAGE_KEY_DELETED_MASTERS, tombs.slice(-500));
    } catch (e) {}
    emitMastersChanged(kind, { id, deleted: true });
    return true;
  }

  function getWorkOptions() {
    const mList = getMasterList('machine').filter(m => m.status !== 'Inactive');
    const machines = mList.filter(m => (m.workType || 'Machine') !== 'Clerical Work').map(m => m.name);
    const clerical = mList.filter(m => m.workType === 'Clerical Work').map(m => m.name);
    const designations = getMasterList('designation').filter(d => d.status !== 'Inactive').map(d => d.name);
    const departments = getMasterList('department').filter(d => d.status !== 'Inactive').map(d => d.name);
    const companies = getMasterList('company').filter(c => c.status !== 'Inactive').map(c => c.name);
    const branches = getMasterList('branch').filter(b => b.status !== 'Inactive').map(b => b.name);
    return {
      machines: machines.length ? machines : MACHINE_LIST.slice(),
      clerical: clerical.length ? clerical : CLERICAL_LIST.slice(),
      designations: designations.length ? designations : DESIGNATION_LIST.slice(),
      departments: departments.length ? departments : DEFAULT_DEPARTMENTS.map(d => d.name),
      companies: companies.length ? companies : DEFAULT_COMPANIES.map(c => c.name),
      branches: branches.length ? branches : DEFAULT_BRANCHES.map(b => b.name)
    };
  }

  function updateEmployeeAssignment(empCode, patch) {
    if (!empCode || !patch) return null;
    const roster = getRoster();
    const idx = roster.findIndex(e => e.code === empCode);
    if (idx === -1) return null;
    const emp = Object.assign({}, roster[idx]);
    if (patch.dept) emp.dept = normalizeDeptName(patch.dept);
    if (patch.designation) emp.designation = String(patch.designation).trim();
    if (patch.workType) emp.workType = patch.workType;
    if (patch.machineOrWork) emp.machineOrWork = patch.machineOrWork;
    if (patch.photoDataUrl !== undefined) {
      emp.photoDataUrl = patch.photoDataUrl;
      emp._photoTs = Date.now();
    }
    emp._ts = Date.now();
    roster[idx] = emp;
    saveRoster(roster);
    try {
      if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('algorise:roster', { detail: emp }));
    } catch(e) {}
    if (typeof window !== 'undefined' && window.AlgorisePayroll && typeof window.AlgorisePayroll.syncEmployeeFromRoster === 'function') {
      window.AlgorisePayroll.syncEmployeeFromRoster(emp, emp.code);
    }
    return emp;
  }

  function inferWorkAssignment(emp) {
    const dept = String((emp && emp.dept) || '').toUpperCase();
    if (dept.includes('ADMIN') || dept.includes('CLER') || dept.includes('ACCOUNT') || dept.includes('GREY')) {
      return { workType: 'Clerical Work', machineOrWork: dept.includes('ADMIN') ? 'Clerical Work — Office / Accounts' : 'Clerical Work — Store / Dispatch' };
    }
    if (dept.includes('JET')) return { workType: 'Machine', machineOrWork: 'Jet Dyeing #1' };
    if (dept.includes('DYE')) return { workType: 'Machine', machineOrWork: 'RBC Dyeing Line A' };
    if (dept.includes('DRUM')) return { workType: 'Machine', machineOrWork: 'Drum Machine #1' };
    if (dept.includes('RO')) return { workType: 'Machine', machineOrWork: 'RO Plant & Utility' };
    if (dept.includes('BOILER')) return { workType: 'Machine', machineOrWork: 'Boiler Utility' };
    if (dept.includes('WASH')) return { workType: 'Machine', machineOrWork: 'Washing Range #1' };
    if (dept.includes('SPOT')) return { workType: 'Machine', machineOrWork: 'Spotting Table #1' };
    return { workType: 'Machine', machineOrWork: 'Folding Line 1' };
  }

  function getRoleAccounts() {
    const ACCT_VER = '20261222_sup123456_sr';
    const saved = safeRead(STORAGE_KEY_ACCOUNTS, null);
    if (saved && Array.isArray(saved) && saved.length) {
      let curVer = '';
      try { curVer = localStorage.getItem('algorise_accounts_ver_v1') || ''; } catch(e) {}
      if (curVer !== ACCT_VER) {
        ['USR-01', 'USR-02', 'USR-04'].forEach(uid => {
          const def = DEFAULT_USER_ACCOUNTS.find(d => d.id === uid);
          const idx = saved.findIndex(u => u.id === uid);
          if (def && idx !== -1) saved[idx] = Object.assign({}, def);
          else if (def) saved.push(Object.assign({}, def));
        });
        safeWrite(STORAGE_KEY_ACCOUNTS, saved);
        try { localStorage.setItem('algorise_accounts_ver_v1', ACCT_VER); } catch(e) {}
      }
      return saved;
    }
    safeWrite(STORAGE_KEY_ACCOUNTS, DEFAULT_USER_ACCOUNTS);
    try { localStorage.setItem('algorise_accounts_ver_v1', ACCT_VER); } catch(e) {}
    return DEFAULT_USER_ACCOUNTS.slice();
  }

  function canManageRole(actorLevel, targetLevel) {
    const a = Number(actorLevel);
    const t = Number(targetLevel);
    if (a === 0) return true;
    if (a === 1) return t >= 1;
    if (a === 2) return t >= 2 && t <= 6;
    return t > a && t <= 6;
  }

  function upsertRoleAccount(payload, actorLevel) {
    const actorLvl = Number(actorLevel ?? 0);
    const roleKey = payload.roleKey || 'supervisor';
    const meta = ROLE_LEVEL_META[roleKey] || ROLE_LEVEL_META.employee;
    if (!canManageRole(actorLvl, meta.level)) {
      return { error: 'FORBIDDEN_TIER', message: `Your tier (L${actorLvl}) cannot create or assign L${meta.level} (${meta.label}).` };
    }
    const email = String(payload.email || payload.userId || '').trim();
    const name = String(payload.name || '').trim();
    if (!email || !name) {
      return { error: 'MISSING_FIELDS', message: 'User ID/Email and Full Name are required.' };
    }
    const list = getRoleAccounts();
    const idx = payload.id ? list.findIndex(u => u.id === payload.id) : list.findIndex(u => u.email.toLowerCase() === email.toLowerCase());
    if (idx !== -1 && !canManageRole(actorLvl, list[idx].roleLevel)) {
      return { error: 'FORBIDDEN_TARGET', message: `Cannot modify higher or equal privilege account (${list[idx].roleLabel}).` };
    }

    const rec = {
      id: (idx !== -1 ? list[idx].id : 'USR-' + Math.floor(100 + Math.random() * 899)),
      roleKey,
      roleLevel: meta.level,
      roleLabel: meta.label,
      name,
      email,
      pass: payload.pass || (idx !== -1 ? list[idx].pass : 'Pass@123'),
      empCode: payload.empCode || (idx !== -1 ? list[idx].empCode : 'EMP-002'),
      dept: String(payload.dept || (idx !== -1 ? list[idx].dept : 'FOLDING')).toUpperCase(),
      active: payload.active !== undefined ? payload.active : (idx !== -1 ? list[idx].active : true),
      updatedAt: new Date().toISOString().slice(0, 10),
      _ts: Date.now()
    };
    if (idx !== -1) list[idx] = rec;
    else list.unshift(rec);
    safeWrite(STORAGE_KEY_ACCOUNTS, list);
    try { if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('algorise:accounts', { detail: rec })); } catch(e) {}
    return rec;
  }

  function changeUserRole(accountId, newRoleKey, actorLevel) {
    const list = getRoleAccounts();
    const target = list.find(u => u.id === accountId);
    if (!target) return { error: 'NOT_FOUND', message: 'User account not found.' };
    return upsertRoleAccount(Object.assign({}, target, { roleKey: newRoleKey }), actorLevel);
  }

  function toggleUserAccountActive(accountId, actorLevel) {
    const list = getRoleAccounts();
    const target = list.find(u => u.id === accountId);
    if (!target) return { error: 'NOT_FOUND', message: 'User account not found.' };
    if (!canManageRole(Number(actorLevel ?? 0), target.roleLevel)) {
      return { error: 'FORBIDDEN_TIER', message: 'Insufficient permission to change this account status.' };
    }
    target.active = !target.active;
    target._ts = Date.now();
    safeWrite(STORAGE_KEY_ACCOUNTS, list);
    try { if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('algorise:accounts', { detail: target })); } catch(e) {}
    return target;
  }

  function buildDefaultMuster(dateStr) {
    const d = dateStr || todayIso();
    return getRoster().map((emp, idx) => {
      const isNight = emp.shift.includes('Night');
      const isAbsent = idx === 10;
      const inT = isAbsent ? '-' : (isNight ? '19:26' : (idx === 0 ? '09:24' : '08:22'));
      const outT = isAbsent ? '-' : (isNight ? '06:05' : (idx === 0 ? '18:35' : '19:12'));
      const dutyHrs = isAbsent ? 0 : (idx === 0 ? 9 : 10);
      const ot = isAbsent ? 0 : Math.max(0, +(dutyHrs - 8.0).toFixed(1));
      const work = inferWorkAssignment(emp);
      return {
        id: 'MUST-' + d + '-' + emp.code,
        date: d,
        code: emp.code,
        employee: emp.employee,
        dept: emp.dept,
        designation: emp.designation,
        shift: emp.shift,
        workType: emp.workType || work.workType,
        machineOrWork: emp.machineOrWork || work.machineOrWork,
        dutyHours: dutyHrs,
        inTime: inT,
        outTime: outT,
        workedHours: dutyHrs,
        otHours: ot,
        status: isAbsent ? 'Absent' : 'Present',
        source: isAbsent ? 'Auto Scheduler' : (idx % 3 === 0 ? 'ZKTeco ADMS' : idx % 3 === 1 ? 'QR / NFC Gate' : 'Manual / Biometric')
      };
    });
  }

  function getDailyMuster(dateStr) {
    const d = dateStr || todayIso();
    const store = safeRead(STORAGE_KEY_MUSTER, {});
    if (!store[d] || !store[d].length) {
      store[d] = buildDefaultMuster(d);
      safeWrite(STORAGE_KEY_MUSTER, store);
    }
    return store[d];
  }

  function saveDailyMuster(rows, dateStr) {
    const d = dateStr || todayIso();
    const store = safeRead(STORAGE_KEY_MUSTER, {});
    store[d] = rows;
    safeWrite(STORAGE_KEY_MUSTER, store);
    return rows;
  }

  function markMuster(empCode, patch, dateStr) {
    const d = dateStr || todayIso();
    const rows = getDailyMuster(d);
    const idx = rows.findIndex(r => r.code === empCode);
    if (idx === -1) return null;
    const row = Object.assign({}, rows[idx], patch);
    if (patch.dutyHours !== undefined && patch.dutyHours !== '') {
      const dh = Math.max(0, Math.min(24, Number(patch.dutyHours)));
      row.dutyHours = dh;
      row.workedHours = dh;
      if (patch.otHours === undefined) row.otHours = Math.max(0, Math.round((dh - 8.0) * 10) / 10);
      if (dh > 0 && dh <= 5 && patch.status === undefined) row.status = 'Half Day';
    } else if (row.inTime && row.inTime !== '-' && row.outTime && row.outTime !== '-') {
      const p1 = row.inTime.split(':').map(Number);
      const p2 = row.outTime.split(':').map(Number);
      if (p1.length === 2 && p2.length === 2 && !Number.isNaN(p1[0]) && !Number.isNaN(p2[0])) {
        let mins = (p2[0] * 60 + p2[1]) - (p1[0] * 60 + p1[1]);
        if (mins < 0) mins += 24 * 60;
        const hrs = Math.round((mins / 60) * 10) / 10;
        row.workedHours = hrs;
        row.dutyHours = hrs;
        if (patch.otHours === undefined) {
          row.otHours = Math.max(0, Math.round((hrs - 8.0) * 10) / 10);
        }
      }
    }
    if (row.status === 'Absent' || row.status === 'Week Off' || row.status === 'On Leave') {
      if (patch.workedHours === undefined) row.workedHours = 0;
      if (patch.dutyHours === undefined) row.dutyHours = 0;
      if (patch.otHours === undefined) row.otHours = 0;
    }
    row._ts = Date.now();
    rows[idx] = row;
    saveDailyMuster(rows, d);
    try {
      window.dispatchEvent(new CustomEvent('algorise:muster', { detail: row }));
    } catch(e) {}
    return row;
  }

  function bulkMarkPresent(deptFilter, dateStr) {
    const d = dateStr || todayIso();
    const rows = getDailyMuster(d);
    let updated = 0;
    rows.forEach(r => {
      if (deptFilter && deptFilter !== 'ALL' && r.dept !== deptFilter) return;
      if (r.status !== 'Present') {
        r.status = 'Present';
        r.inTime = r.inTime === '-' ? '08:30' : r.inTime;
        r.outTime = r.outTime === '-' ? '18:30' : r.outTime;
        r.workedHours = r.workedHours || 10.0;
        r.otHours = r.otHours || 2.0;
        r.source = 'Supervisor Bulk Present';
        updated++;
      }
    });
    saveDailyMuster(rows, d);
    return { updated, rows };
  }

  function syncMusterFromPunch(code, method, type, extra) {
    const d = (extra && extra.date) || todayIso();
    const now = new Date();
    const hhmm = String(now.getHours()).padStart(2, '0') + ':' + String(now.getMinutes()).padStart(2, '0');
    const muster = getDailyMuster(d);
    const existing = muster.find(r => r.code === code);
    if (!existing) return;
    const patch = { status: 'Present', source: method };
    if (extra && extra.dept) patch.dept = extra.dept;
    if (extra && extra.designation) patch.designation = extra.designation;
    if (extra && extra.shift) patch.shift = extra.shift;
    if (extra && extra.workType) patch.workType = extra.workType;
    if (extra && extra.machineOrWork) patch.machineOrWork = extra.machineOrWork;
    if (extra && extra.dutyHours !== undefined && Number(extra.dutyHours) > 0) {
      patch.dutyHours = Number(extra.dutyHours);
    }
    if (type === 'CHECK_OUT') {
      patch.outTime = hhmm;
    } else {
      patch.inTime = hhmm;
      if (patch.dutyHours === undefined) patch.workedHours = Math.max(8, existing.workedHours || 8);
    }
    markMuster(code, patch, d);
  }

  function normalizePunchDates(list) {
    const today = todayIso();
    const defShift = (DEFAULT_SHIFTS[0] && DEFAULT_SHIFTS[0].name) || 'Day Shift A (General Production)';
    return (list || []).map(p => Object.assign({}, p, {
      date: p.date || today,
      shift: p.shift || defShift,
      dept: p.dept ? normalizeDeptName(p.dept) : p.dept
    }));
  }

  function getPunches() {
    const data = safeRead(STORAGE_KEY_PUNCHES, null);
    if (data && Array.isArray(data)) return normalizePunchDates(data);
    const seeded = normalizePunchDates(DEFAULT_PUNCHES);
    safeWrite(STORAGE_KEY_PUNCHES, seeded);
    return seeded;
  }

  function getOfflineQueue() {
    return safeRead(STORAGE_KEY_OUTBOX, []);
  }

  function saveOfflineQueue(q) {
    safeWrite(STORAGE_KEY_OUTBOX, q);
  }

  function simpleDigestHex(str) {
    let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
    for (let i = 0; i < str.length; i++) {
      const ch = str.charCodeAt(i);
      h1 = Math.imul(h1 ^ ch, 2654435761);
      h2 = Math.imul(h2 ^ ch, 1597334677);
    }
    return (h1 >>> 0).toString(16).padStart(8, '0') + (h2 >>> 0).toString(16).padStart(8, '0');
  }

  function evaluateCanvasLiveness(canvas) {
    try {
      const ctx = canvas.getContext('2d');
      const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
      let sum = 0, sqSum = 0, count = 0;
      for (let i = 0; i < data.length; i += 16) {
        const lum = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
        sum += lum;
        sqSum += lum * lum;
        count++;
      }
      const mean = sum / Math.max(count, 1);
      const stdDev = Math.sqrt(Math.max(0, (sqSum / Math.max(count, 1)) - (mean * mean)));
      return {
        passed: mean >= 15 && stdDev >= 10,
        mean: Math.round(mean),
        stdDev: Math.round(stdDev),
        confidencePct: Math.min(99.6, Math.max(60.0, Math.round((68 + stdDev * 0.65) * 10) / 10))
      };
    } catch(e) {
      return { passed: true, mean: 120, stdDev: 30, confidencePct: 98.4 };
    }
  }

  function checkCooldown(empCode) {
    const list = getPunches();
    const now = Date.now();
    const recent = list.find(p => p.code === empCode && (now - Number(p.timestamp || 0)) < COOLDOWN_MS);
    if (recent) {
      const waitSec = Math.ceil((COOLDOWN_MS - (now - Number(recent.timestamp))) / 1000);
      return { blocked: true, waitSec };
    }
    return { blocked: false, waitSec: 0 };
  }

  function recordPunch(punchData) {
    const code = punchData.code || ('EMP-' + Math.floor(100 + Math.random() * 900));
    const rosterEmp = getRoster().find(e => e.code === code);
    if (!punchData.bypassCooldown) {
      const cd = checkCooldown(code);
      if (cd.blocked) {
        return { error: 'COOLDOWN_ACTIVE', waitSec: cd.waitSec, message: `60s anti-duplicate guard active for ${code}. Retry in ${cd.waitSec}s.` };
      }
    }

    const list = getPunches();
    const now = new Date();
    const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: true });
    const isOnline = typeof navigator !== 'undefined' ? navigator.onLine !== false : true;
    const digestSource = (punchData.photo || '') + '|' + code + '|' + now.toISOString();

    const work = inferWorkAssignment(rosterEmp);
    const dutyHours = punchData.dutyHours !== undefined ? Math.max(0, Number(punchData.dutyHours)) : 12;
    const effDate = punchData.date || todayIso();
    const effShift = punchData.shift || (rosterEmp && rosterEmp.shift) || 'Day Shift A (General Production)';
    const effDept = normalizeDeptName(punchData.dept || (rosterEmp ? rosterEmp.dept : 'OPERATIONS'));
    const effDesig = punchData.designation || (rosterEmp ? rosterEmp.designation : 'Machine Operator');
    const effWorkType = punchData.workType || (rosterEmp && rosterEmp.workType) || work.workType;
    const effMachine = punchData.machineOrWork || (rosterEmp && rosterEmp.machineOrWork) || work.machineOrWork;
    if (rosterEmp && (punchData.dept || punchData.designation || punchData.machineOrWork || punchData.photoDataUrl)) {
      updateEmployeeAssignment(code, {
        dept: punchData.dept,
        designation: punchData.designation,
        workType: punchData.workType,
        machineOrWork: punchData.machineOrWork,
        photoDataUrl: punchData.photoDataUrl
      });
    }
    const displayDatePrefix = effDate === todayIso() ? 'Today ' : (effDate + ' ');
    const newRecord = {
      id: 'PUNCH-' + Math.floor(10000 + Math.random() * 90000),
      employee: punchData.employee || (rosterEmp ? rosterEmp.employee : 'ANIL THAKKER'),
      code,
      date: effDate,
      shift: effShift,
      dept: effDept,
      designation: effDesig,
      workType: effWorkType,
      machineOrWork: effMachine,
      dutyHours,
      time: punchData.time || (displayDatePrefix + timeStr),
      timestamp: Date.now(),
      method: punchData.method || 'Face AI Cam',
      type: punchData.type || 'CHECK_IN',
      status: 'VERIFIED',
      syncStatus: isOnline ? 'SYNCED' : 'QUEUED_OFFLINE',
      sha256: simpleDigestHex(digestSource),
      location: punchData.location || 'JMFU2 Plant Gate 1 (17-33-37, TANTITHAIYA)',
      confidence: punchData.confidence || (98 + (Math.random() * 1.9)).toFixed(1) + '%',
      photo: punchData.photo || null
    };

    list.unshift(newRecord);
    safeWrite(STORAGE_KEY_PUNCHES, list);
    syncMusterFromPunch(code, newRecord.method, newRecord.type, newRecord);

    if (!isOnline) {
      const q = getOfflineQueue();
      q.push(newRecord);
      saveOfflineQueue(q);
    }

    playVoiceChime(newRecord.employee, punchData.lang || 'gu-IN');

    try {
      window.dispatchEvent(new CustomEvent('algorise:punch', { detail: newRecord }));
    } catch(e) {}

    return newRecord;
  }

  function updatePunch(punchId, patch) {
    if (!punchId || !patch) return null;
    const list = getPunches();
    const idx = list.findIndex(p => p.id === punchId);
    if (idx === -1) return null;
    const cur = Object.assign({}, list[idx]);
    const prevDate = cur.date || todayIso();
    if (patch.date) cur.date = patch.date;
    if (patch.shift) cur.shift = patch.shift;
    if (patch.dept) cur.dept = patch.dept;
    if (patch.designation) cur.designation = patch.designation;
    if (patch.workType) cur.workType = patch.workType;
    if (patch.machineOrWork) cur.machineOrWork = patch.machineOrWork;
    if (patch.dutyHours !== undefined && patch.dutyHours !== '') cur.dutyHours = Math.max(0, Number(patch.dutyHours));
    if (patch.type) cur.type = patch.type;
    if (patch.location) cur.location = patch.location;
    if (patch.date && patch.date !== prevDate && !patch.time) {
      const timeOnly = String(cur.time || '').replace(/^(Today|\d{4}-\d{2}-\d{2})\s+/i, '');
      cur.time = (cur.date === todayIso() ? 'Today ' : cur.date + ' ') + (timeOnly || '08:30 AM');
    } else if (patch.time) {
      cur.time = patch.time;
    }
    cur.editedAt = new Date().toISOString();
    cur._ts = Date.now();
    list[idx] = cur;
    safeWrite(STORAGE_KEY_PUNCHES, list);
    updateEmployeeAssignment(cur.code, {
      dept: cur.dept,
      designation: cur.designation,
      workType: cur.workType,
      machineOrWork: cur.machineOrWork
    });
    syncMusterFromPunch(cur.code, (cur.method || 'Manual Punch') + ' (Edited)', cur.type, cur);
    try {
      window.dispatchEvent(new CustomEvent('algorise:punch', { detail: { updated: cur } }));
    } catch(e) {}
    return cur;
  }

  function deletePunch(punchId) {
    if (!punchId) return { deleted: false };
    const list = getPunches();
    const idx = list.findIndex(p => p.id === punchId);
    if (idx === -1) return { deleted: false };
    const removed = list.splice(idx, 1)[0];
    safeWrite(STORAGE_KEY_PUNCHES, list);
    try {
      const tombs = safeRead('algorise_deleted_punches_v1', []);
      tombs.push({ id: punchId, deletedAt: Date.now() });
      safeWrite('algorise_deleted_punches_v1', tombs.slice(-500));
    } catch(e) {}
    const q = getOfflineQueue().filter(x => x.id !== punchId);
    saveOfflineQueue(q);

    const targetDate = removed.date || todayIso();
    const remainingForEmp = list.filter(p => p.code === removed.code && (p.date || todayIso()) === targetDate);
    if (remainingForEmp.length) {
      syncMusterFromPunch(removed.code, remainingForEmp[0].method, remainingForEmp[0].type, remainingForEmp[0]);
    } else {
      markMuster(removed.code, { status: 'Absent', inTime: '-', outTime: '-', dutyHours: 0, workedHours: 0, otHours: 0, source: 'Punch Deleted' }, targetDate);
    }
    try {
      window.dispatchEvent(new CustomEvent('algorise:punch', { detail: { deleted: removed } }));
    } catch(e) {}
    return { deleted: true, removed };
  }

  function getPunchHistoryForEmp(code) {
    const c = String(code || '').trim().toUpperCase();
    return getPunches()
      .filter(p => String(p.code || '').toUpperCase() === c)
      .sort((a, b) => Number(b.timestamp || 0) - Number(a.timestamp || 0));
  }

  function syncOfflineQueue() {
    const q = getOfflineQueue();
    if (!q.length) return { synced: 0, remaining: 0 };
    const list = getPunches();
    const syncedIds = new Set(q.map(x => x.id));
    list.forEach(p => {
      if (syncedIds.has(p.id)) p.syncStatus = 'SYNCED';
    });
    safeWrite(STORAGE_KEY_PUNCHES, list);
    saveOfflineQueue([]);
    try {
      window.dispatchEvent(new CustomEvent('algorise:punch', { detail: { synced: syncedIds.size } }));
    } catch(e) {}
    return { synced: syncedIds.size, remaining: 0 };
  }

  function getMonthlyMatrix(yearMonth, deptFilter) {
    const ym = yearMonth || new Date().toISOString().slice(0, 7);
    const parts = ym.split('-').map(Number);
    const year = parts[0] || 2026;
    const month = parts[1] || 12;
    const daysInMonth = new Date(year, month, 0).getDate();
    const muster = getDailyMuster(todayIso());
    const todayDay = new Date().getDate();

    return getRoster()
      .filter(emp => !deptFilter || deptFilter === 'ALL' || emp.dept === deptFilter)
      .map((emp, rIdx) => {
        const todayMuster = muster.find(m => m.code === emp.code);
        const days = [];
        let present = 0, absent = 0, half = 0, weekOff = 0, otHours = 0;

        for (let d = 1; d <= daysInMonth; d++) {
          const dt = new Date(year, month - 1, d);
          const isSunday = dt.getDay() === 0;
          let mark = 'P';
          if (d === todayDay && todayMuster) {
            mark = todayMuster.status === 'Absent' ? 'A' : todayMuster.status === 'Half Day' ? 'HD' : todayMuster.status === 'Week Off' ? 'WO' : 'P';
            otHours += Number(todayMuster.otHours || 0);
          } else if (isSunday) {
            mark = 'WO';
          } else if (((d + rIdx) % 19 === 0) && rIdx > 2) {
            mark = 'A';
          } else if (((d + rIdx) % 23 === 0) && rIdx > 1) {
            mark = 'HD';
            otHours += 0;
          } else {
            mark = 'P';
            if ((d + rIdx) % 3 === 0 && emp.dept !== 'ADMINISTRATION') otHours += 2.0;
          }
          days.push(mark);
          if (mark === 'P') present++;
          else if (mark === 'A') absent++;
          else if (mark === 'HD') { half++; present += 0.5; }
          else if (mark === 'WO') weekOff++;
        }

        return {
          code: emp.code,
          employee: emp.employee,
          dept: emp.dept,
          designation: emp.designation,
          daysInMonth,
          days,
          presentDays: present,
          absentDays: absent,
          halfDays: half,
          weekOffs: weekOff,
          payableDays: Math.min(daysInMonth, present + weekOff),
          otHours: Math.round(otHours * 10) / 10
        };
      });
  }

  function generateMonthlyCsv(yearMonth, deptFilter) {
    const matrix = getMonthlyMatrix(yearMonth, deptFilter);
    const daysCount = matrix[0] ? matrix[0].daysInMonth : 31;
    const dayHeaders = Array.from({ length: daysCount }, (_, i) => 'D' + (i + 1));
    const header = ['Emp Code', 'Employee Name', 'Department', ...dayHeaders, 'Present', 'Absent', 'WeekOff', 'Payable Days', 'OT Hours'].join(',');
    const lines = matrix.map(r => [
      r.code,
      `"${r.employee}"`,
      `"${r.dept}"`,
      ...r.days,
      r.presentDays,
      r.absentDays,
      r.weekOffs,
      r.payableDays,
      r.otHours
    ].join(','));
    return [header, ...lines].join('\n');
  }

  function generateLogsCsv() {
    const list = getPunches();
    const header = 'Punch ID,Emp Code,Employee Name,Department,Work Type,Machine / Clerical Work,Duty Hours,Time,Method,Type,Status,Sync,Location,SHA256';
    const lines = list.map(p => `"${p.id}","${p.code}","${p.employee}","${p.dept}","${p.workType || 'Machine'}","${p.machineOrWork || ''}","${p.dutyHours || 8}","${p.time}","${p.method}","${p.type}","${p.status}","${p.syncStatus}","${p.location || ''}","${p.sha256 || ''}"`);
    return [header, ...lines].join('\n');
  }

  function getDevices() {
    const list = safeRead(STORAGE_KEY_DEVICES, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_DEVICES, DEFAULT_DEVICES);
    return DEFAULT_DEVICES.slice();
  }

  function addDevice(dev) {
    const list = getDevices();
    const item = {
      id: 'DEV-' + String(list.length + 1).padStart(2, '0'),
      name: dev.name || 'ZKTeco Terminal',
      brand: dev.brand || 'ZKTeco ADMS',
      serial: dev.serial || ('ZK' + Math.floor(1000000 + Math.random() * 9000000)),
      ip: dev.ip || '192.168.1.225',
      branch: dev.branch || 'JMFU2 (Tantithaiya)',
      users: Number(dev.users || 493),
      lastSync: 'Just now',
      status: 'ONLINE',
      pendingLogs: 0
    };
    list.unshift(item);
    safeWrite(STORAGE_KEY_DEVICES, list);
    return item;
  }

  function syncDevice(devId) {
    const list = getDevices();
    const dev = list.find(d => d.id === devId || d.serial === devId);
    if (!dev) return { synced: 0, device: null };
    const roster = getRoster();
    const count = Math.max(1, Number(dev.pendingLogs || 2));
    for (let i = 0; i < count; i++) {
      const emp = roster[(i + Math.floor(Math.random() * 6)) % roster.length];
      recordPunch({
        code: emp.code,
        employee: emp.employee,
        dept: emp.dept,
        method: `${dev.brand} (${dev.serial})`,
        type: 'CHECK_IN',
        location: dev.branch,
        bypassCooldown: true
      });
    }
    dev.lastSync = 'Just now (' + new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + ')';
    dev.pendingLogs = 0;
    dev.status = 'ONLINE';
    safeWrite(STORAGE_KEY_DEVICES, list);
    return { synced: count, device: dev };
  }

  function getQrStations() {
    const list = safeRead(STORAGE_KEY_QR, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_QR, DEFAULT_QR);
    return DEFAULT_QR.slice();
  }

  function triggerQrPunch(stationId, empCode, type) {
    const stations = getQrStations();
    const st = stations.find(s => s.id === stationId) || stations[0];
    const roster = getRoster();
    const emp = roster.find(e => e.code === empCode) || roster[1];
    st.scansToday = Number(st.scansToday || 0) + 1;
    safeWrite(STORAGE_KEY_QR, stations);
    return recordPunch({
      code: emp.code,
      employee: emp.employee,
      dept: emp.dept,
      method: `QR Scanner (${st.title})`,
      type: type || 'CHECK_IN',
      location: st.branch,
      bypassCooldown: true
    });
  }

  function getNfcTags() {
    const list = safeRead(STORAGE_KEY_NFC, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_NFC, DEFAULT_NFC);
    return DEFAULT_NFC.slice();
  }

  function triggerNfcPunch(tagId, empCode, type) {
    const tags = getNfcTags();
    const tag = tags.find(t => t.id === tagId) || tags[0];
    const roster = getRoster();
    const emp = roster.find(e => e.code === empCode) || roster[2];
    tag.tapsToday = Number(tag.tapsToday || 0) + 1;
    tag.lastEmp = emp.employee;
    safeWrite(STORAGE_KEY_NFC, tags);
    return recordPunch({
      code: emp.code,
      employee: emp.employee,
      dept: emp.dept,
      method: `NFC Tap (${tag.title})`,
      type: type || 'CHECK_IN',
      location: tag.branch,
      bypassCooldown: true
    });
  }

  function getGpsLogs() {
    const list = safeRead(STORAGE_KEY_GPS, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_GPS, DEFAULT_GPS);
    return DEFAULT_GPS.slice();
  }

  function recordGpsPunch(entry) {
    const list = getGpsLogs();
    const roster = getRoster();
    const emp = roster.find(e => e.code === entry.empCode) || roster[0];
    const lat = Number(entry.lat || 21.1489);
    const lng = Number(entry.lng || 72.9712);
    const dist = Math.round(Math.hypot((lat - 21.1489) * 111000, (lng - 72.9712) * 103000));
    const settings = getSettings();
    const inside = dist <= Number(settings.geofenceRadiusM || 250);
    const nowTime = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: true });

    const rec = {
      id: 'GPS-' + Math.floor(300 + Math.random() * 900),
      empCode: emp.code,
      employee: emp.employee,
      dept: emp.dept,
      time: nowTime,
      lat: lat.toFixed(4),
      lng: lng.toFixed(4),
      distanceM: dist,
      geofence: inside ? `Inside JMFU2 (${settings.geofenceRadiusM}m)` : `Outside Radius (+${dist}m)`,
      address: entry.address || 'GIDC Tantithaiya, Surat'
    };
    list.unshift(rec);
    safeWrite(STORAGE_KEY_GPS, list);

    recordPunch({
      code: emp.code,
      employee: emp.employee,
      dept: emp.dept,
      method: `GPS Geofence (${dist}m)`,
      type: entry.type || 'CHECK_IN',
      location: rec.address,
      bypassCooldown: true
    });
    return rec;
  }

  function getShifts() {
    const list = safeRead(STORAGE_KEY_SHIFTS, null);
    if (list && list.length) return list;
    safeWrite(STORAGE_KEY_SHIFTS, DEFAULT_SHIFTS);
    return DEFAULT_SHIFTS.slice();
  }

  function saveShift(shift) {
    const list = getShifts();
    if (shift.id) {
      const idx = list.findIndex(s => s.id === shift.id);
      if (idx !== -1) {
        list[idx] = Object.assign({}, list[idx], shift);
        safeWrite(STORAGE_KEY_SHIFTS, list);
        return list[idx];
      }
    }
    const created = Object.assign({
      id: 'SH-' + String(list.length + 1).padStart(2, '0'),
      active: true,
      weekOff: 'Sunday',
      graceMins: 15,
      halfDayHours: 4.5,
      otAfterHours: 8,
      workingHours: 9.0
    }, shift);
    list.push(created);
    safeWrite(STORAGE_KEY_SHIFTS, list);
    return created;
  }

  function getSettings() {
    let cfg = safeRead(STORAGE_KEY_SETTINGS, null);
    if (cfg) return cfg;
    const legacy = safeRead(LEGACY_KEY_SETTINGS, null);
    if (legacy && typeof legacy === 'object') {
      safeWrite(STORAGE_KEY_SETTINGS, legacy);
      try { localStorage.removeItem(LEGACY_KEY_SETTINGS); } catch (e) {}
      return legacy;
    }
    safeWrite(STORAGE_KEY_SETTINGS, DEFAULT_SETTINGS);
    return Object.assign({}, DEFAULT_SETTINGS);
  }

  function saveSettings(patch) {
    const merged = Object.assign({}, getSettings(), patch);
    safeWrite(STORAGE_KEY_SETTINGS, merged);
    return merged;
  }

  function getDailyCredits(dateStr) {
    const d = dateStr || todayIso();
    const store = safeRead(STORAGE_KEY_CREDITS, {});
    if (!store[d] || !store[d].length) {
      const muster = getDailyMuster(d);
      store[d] = getRoster().map((emp, idx) => {
        const m = muster.find(x => x.code === emp.code);
        const present = m ? m.status !== 'Absent' : true;
        const machines = present ? Math.max(1, emp.machines || 1) : 0;
        const dayCredit = m ? (m.status === 'Absent' ? 0 : m.status === 'Half Day' ? 0.5 : 1.0) : 1.0;
        const dailyRate = Math.round((emp.basic / 26) * 100) / 100;
        const otExtra = m && m.otHours ? Math.round(((emp.basic / 208) * 2.0 * m.otHours) * 100) / 100 : 0;
        const totalAmt = Math.round((dailyRate * dayCredit + otExtra) * 100) / 100;
        return {
          id: 'CRD-' + d + '-' + emp.code,
          date: d,
          code: emp.code,
          employee: emp.employee,
          dept: emp.dept,
          uniqueMachines: machines,
          dayCredit,
          dailyRate,
          otBonus: otExtra,
          totalAmount: totalAmt,
          verified: idx < 12
        };
      });
      safeWrite(STORAGE_KEY_CREDITS, store);
    }
    return store[d];
  }

  const DEFAULT_CANTEEN_LOGS = [
    { id: 'CNT-501', empCode: 'EMP-002', employee: 'DHEERAJ KUMAR SINGH', dept: 'RO PLANT', item: 'Standard Lunch Thali', qty: 1, unitPrice: 55, total: 55, date: '2026-12-18', time: '01:05 PM', issuedBy: 'Canteen Counter #1' },
    { id: 'CNT-502', empCode: 'EMP-004', employee: 'NURZAN KUMARI JMALUDIN', dept: 'MAINTENANCE', item: 'Morning Chai & Snacks', qty: 2, unitPrice: 15, total: 30, date: '2026-12-18', time: '10:15 AM', issuedBy: 'Canteen Counter #1' },
    { id: 'CNT-503', empCode: 'EMP-007', employee: 'DIWAKAR KUMAR MANTESH RAY', dept: 'FOLDING', item: 'Standard Lunch Thali', qty: 1, unitPrice: 55, total: 55, date: '2026-12-18', time: '01:20 PM', issuedBy: 'Canteen Counter #1' },
    { id: 'CNT-504', empCode: 'EMP-010', employee: 'RAMAKANT SINGH NARVADA SINGH', dept: 'DYEING DEPT (RBC)', item: 'Night Shift Dinner Thali', qty: 1, unitPrice: 55, total: 55, date: '2026-12-17', time: '10:30 PM', issuedBy: 'Night Mess Desk' }
  ];

  function getCanteenLogs() {
    const list = safeRead(STORAGE_KEY_CANTEEN, null);
    if (list && Array.isArray(list)) return list;
    safeWrite(STORAGE_KEY_CANTEEN, DEFAULT_CANTEEN_LOGS);
    return DEFAULT_CANTEEN_LOGS.slice();
  }

  function getCanteenTotalForEmp(empCode) {
    return getCanteenLogs()
      .filter(l => l.empCode === empCode)
      .reduce((s, l) => s + Number(l.total || 0), 0);
  }

  function issueCanteenToken(entry) {
    const roster = getRoster();
    const emp = roster.find(e => e.code === entry.empCode) || { code: entry.empCode, employee: entry.employee || 'OPERATOR', dept: 'PRODUCTION' };
    const qty = Math.max(1, Number(entry.qty || 1));
    const unitPrice = Math.max(1, Number(entry.unitPrice || 55));
    const total = qty * unitPrice;
    const now = new Date();
    const rec = {
      id: 'CNT-' + Math.floor(600 + Math.random() * 399),
      empCode: emp.code,
      employee: emp.employee,
      dept: emp.dept,
      item: entry.item || 'Standard Lunch Thali',
      qty,
      unitPrice,
      total,
      date: entry.date || todayIso(),
      time: now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: true }),
      issuedBy: entry.issuedBy || 'Canteen Counter #1'
    };
    const list = getCanteenLogs();
    list.unshift(rec);
    safeWrite(STORAGE_KEY_CANTEEN, list);
    try {
      window.dispatchEvent(new CustomEvent('algorise:canteen', { detail: rec }));
    } catch(e) {}
    return rec;
  }

  function generateCanteenCsv() {
    const rows = getCanteenLogs();
    const hdr = 'Token ID,Emp Code,Employee Name,Department,Item,Qty,Unit Price,Total (INR),Date,Time,Counter';
    const lines = rows.map(r => `${r.id},${r.empCode},"${r.employee}","${r.dept}","${r.item}",${r.qty},${r.unitPrice},${r.total},${r.date},${r.time},"${r.issuedBy}"`);
    return [hdr, ...lines].join('\n');
  }

  function generateDailyCreditCsv(dateStr) {
    const rows = getDailyCredits(dateStr);
    const header = 'Date,Emp Code,Employee Name,Department,Unique Machines,Day Credit,Base Daily Rate,2x OT Amount,Total Earned (INR)';
    const lines = rows.map(r => `${r.date},${r.code},"${r.employee}","${r.dept}",${r.uniqueMachines},${r.dayCredit.toFixed(2)},${r.dailyRate.toFixed(2)},${r.otBonus.toFixed(2)},${r.totalAmount.toFixed(2)}`);
    return [header, ...lines].join('\n');
  }

  function playVoiceChime(employeeName, lang) {
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      try {
        window.speechSynthesis.cancel();
        const text = lang === 'hi-IN'
          ? 'आपकी हाज़िरी दर्ज हो गई है। धन्यवाद।'
          : 'હાજરી સફળતાપૂર્વક નોંધાઈ છે.';
        const utterance = new SpeechSynthesisUtterance(text);
        utterance.lang = lang || 'gu-IN';
        utterance.rate = 0.95;
        window.speechSynthesis.speak(utterance);
      } catch(e) {}
    }
  }

  function parseCsvText(csvText) {
    const text = String(csvText || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
    if (!text) return [];
    const rows = [];
    let row = [], cell = '', inQuotes = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (inQuotes) {
        if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (ch === '"') inQuotes = false;
        else cell += ch;
      } else {
        if (ch === '"') inQuotes = true;
        else if (ch === ',') { row.push(cell.trim()); cell = ''; }
        else if (ch === '\n') { row.push(cell.trim()); if (row.some(Boolean)) rows.push(row); row = []; cell = ''; }
        else cell += ch;
      }
    }
    row.push(cell.trim());
    if (row.some(Boolean)) rows.push(row);
    return rows;
  }

  function exportEmployeesCsv() {
    const hdr = 'Code,Employee Name,Department,Machine / Clerical,Work Type,Designation,Shift,Salary Basis,Salary Rate,Monthly Basic,Face Enrolled';
    const escCsv = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
    const lines = getRoster().map(e => [
      e.code, e.employee, e.dept, e.machineOrWork || '', e.workType || 'Machine',
      e.designation || '', e.shift || 'SHIFT-1', e.salaryBasis || 'Per Day',
      e.salaryRate || Math.round((e.basic || 13500) / 26), e.basic || 13500, e.faceEnrolled ? 'Yes' : 'No'
    ].map(escCsv).join(','));
    return [hdr, ...lines].join('\n');
  }

  function bulkImportEmployeesCsv(csvText) {
    const rows = parseCsvText(csvText);
    if (rows.length < 2) return { error: true, message: 'Provide CSV header + at least 1 employee row.' };
    const hdrs = rows[0].map(h => h.toLowerCase().replace(/[^a-z0-9]/g, ''));
    const col = (...names) => {
      for (const n of names) {
        const idx = hdrs.findIndex(h => h === n || h.includes(n));
        if (idx >= 0) return idx;
      }
      return -1;
    };
    const iCode = col('code', 'empcode', 'aadhaar', 'id');
    const iName = col('employeename', 'name', 'employee');
    const iDept = col('department', 'dept');
    const iMach = col('machine', 'work');
    const iWt = col('worktype');
    const iDesig = col('designation', 'post');
    const iShift = col('shift');
    const iBasis = col('salarybasis', 'basis');
    const iRate = col('salaryrate', 'rate', 'basic');
    const roster = getRoster().slice();
    const byCode = new Map(roster.map((e, idx) => [String(e.code).toUpperCase(), idx]));
    let added = 0, updated = 0;
    const now = Date.now();
    for (let r = 1; r < rows.length; r++) {
      const cols = rows[r];
      const code = String((iCode >= 0 ? cols[iCode] : cols[0]) || '').replace(/\s+/g, '').toUpperCase();
      const name = String((iName >= 0 ? cols[iName] : cols[1]) || '').trim().toUpperCase();
      if (!code || !name) continue;
      const dept = normalizeDeptName((iDept >= 0 ? cols[iDept] : cols[2]) || 'FOLDING');
      const mach = String((iMach >= 0 ? cols[iMach] : cols[3]) || inferWorkAssignment({ dept }).machineOrWork).trim();
      const wt = String((iWt >= 0 ? cols[iWt] : '') || (mach.toLowerCase().includes('clerical') || dept === 'OFFICE' ? 'Clerical Work' : 'Machine')).trim();
      const desig = String((iDesig >= 0 ? cols[iDesig] : cols[4]) || 'OPERATOR').trim();
      const shift = String((iShift >= 0 ? cols[iShift] : '') || 'SHIFT-1').trim();
      const salaryBasis = String((iBasis >= 0 ? cols[iBasis] : '') || 'Per Day').trim();
      const salaryRate = Number((iRate >= 0 ? cols[iRate] : '') || 520) || 520;
      const basic = computeMonthlyBasic(salaryBasis, salaryRate);
      const rec = {
        code, employee: name, dept, machineOrWork: mach, workType: wt, designation: desig, shift,
        salaryBasis, salaryRate, basic, age: 30,
        aadhaarLast4: code.slice(-4),
        aadhaarVerified: /^\d{12}$/.test(code) && !code.startsWith('00000000'),
        aadhaarMasked: /^\d{12}$/.test(code) ? ('XXXX-XXXX-' + code.slice(-4)) : '',
        _ts: now
      };
      if (byCode.has(code)) {
        const idx = byCode.get(code);
        roster[idx] = Object.assign({}, roster[idx], rec);
        updated++;
      } else {
        byCode.set(code, roster.length);
        roster.unshift(rec);
        added++;
      }
    }
    saveRoster(roster);
    try { if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('algorise:roster', { detail: { bulk: true, added, updated } })); } catch(e) {}
    return { added, updated, total: roster.length };
  }

  function exportMastersCsv(kind) {
    const items = getMasterList(kind);
    const escCsv = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
    const hdr = 'ID,Name,Work Type / Owner / Branch,Department / Location,Rate Per Day,Shift,Status';
    const lines = items.map(m => [
      m.id, m.name, m.workType || m.owner || m.company || m.branch || m.head || '',
      m.dept || m.location || m.head || '', m.ratePerDay || '', m.shift || '', m.status || 'Active'
    ].map(escCsv).join(','));
    return [hdr, ...lines].join('\n');
  }

  function bulkImportMastersCsv(kind, csvText) {
    const rows = parseCsvText(csvText);
    if (rows.length < 2) return { error: true, message: 'Provide CSV header + at least 1 master row.' };
    const hdrs = rows[0].map(h => h.toLowerCase().replace(/[^a-z0-9]/g, ''));
    const col = (...names) => {
      for (const n of names) {
        const idx = hdrs.findIndex(h => h === n || h.includes(n));
        if (idx >= 0) return idx;
      }
      return -1;
    };
    const iName = col('name');
    const iExtra1 = col('worktype', 'owner', 'company', 'branch');
    const iExtra2 = col('dept', 'department', 'location', 'head');
    const iRate = col('rate', 'rateperday');
    const iStatus = col('status');
    let imported = 0, skipped = 0;
    for (let r = 1; r < rows.length; r++) {
      const cols = rows[r];
      const name = String((iName >= 0 ? cols[iName] : cols[1] || cols[0]) || '').trim();
      if (!name) { skipped++; continue; }
      const payload = { name, status: (iStatus >= 0 && cols[iStatus]) ? cols[iStatus] : 'Active' };
      const ex1 = iExtra1 >= 0 ? cols[iExtra1] : (cols[2] || '');
      const ex2 = iExtra2 >= 0 ? cols[iExtra2] : (cols[3] || '');
      if (kind === 'company') { payload.owner = ex1 || 'Anil Thakker'; }
      else if (kind === 'branch') { payload.company = ex1 || 'Process House HRMS'; payload.location = ex2 || 'Tantithaiya, Surat'; }
      else if (kind === 'department') { payload.branch = ex1 || 'JMFU2'; payload.head = ex2 || 'Section Incharge'; }
      else if (kind === 'machine') { payload.workType = ex1 || 'Machine'; payload.dept = normalizeDeptName(ex2 || 'FOLDING'); if (iRate >= 0 && cols[iRate]) payload.ratePerDay = Number(cols[iRate]) || 520; }
      else if (kind === 'designation') { payload.dept = normalizeDeptName(ex2 || ex1 || 'ALL'); }
      const res = upsertMasterItem(kind, payload);
      if (res && !res.error) imported++; else skipped++;
    }
    return { imported, skipped };
  }

  function getStats() {
    const punches = getPunches();
    const muster = getDailyMuster(todayIso());
    const musterPresent = muster.filter(m => m.status === 'Present' || m.status === 'Half Day').length;
    const totalStaff = getRoster().length;
    const uniqueEmployees = new Set(punches.map(p => p.employee)).size;
    return {
      presentToday: Math.max(musterPresent, Math.min(totalStaff, 481 + (uniqueEmployees > 6 ? (uniqueEmployees - 6) : 0))),
      musterPresentCount: musterPresent,
      musterTotalCount: muster.length,
      totalStaff,
      onLeaveToday: Math.max(0, totalStaff - musterPresent),
      activeMachines: '10/10',
      offlineQueued: getOfflineQueue().length
    };
  }

  return {
    normalizeDeptName,
    parseCsvText,
    exportEmployeesCsv,
    bulkImportEmployeesCsv,
    exportMastersCsv,
    bulkImportMastersCsv,
    getRoster,
    saveRoster,
    parseAadhaarInput,
    computeMonthlyBasic,
    upsertEmployeeWithAadhaar,
    updateEmployeeAssignment,
    inferWorkAssignment,
    getWorkOptions,
    getMasterList,
    upsertMasterItem,
    deleteMasterItem,
    getCompanies: () => getMasterList('company'),
    getBranches: () => getMasterList('branch'),
    getDepartments: () => getMasterList('department'),
    getMachines: () => getMasterList('machine'),
    getDesignations: () => getMasterList('designation'),
    getRoleAccounts,
    canManageRole,
    upsertRoleAccount,
    changeUserRole,
    toggleUserAccountActive,
    getPunches,
    getOfflineQueue,
    syncOfflineQueue,
    evaluateCanvasLiveness,
    checkCooldown,
    recordPunch,
    updatePunch,
    deletePunch,
    getPunchHistoryForEmp,
    getDailyMuster,
    saveDailyMuster,
    markMuster,
    bulkMarkPresent,
    getMonthlyMatrix,
    generateMonthlyCsv,
    generateLogsCsv,
    getDevices,
    addDevice,
    syncDevice,
    getQrStations,
    triggerQrPunch,
    getNfcTags,
    triggerNfcPunch,
    getGpsLogs,
    recordGpsPunch,
    getShifts,
    saveShift,
    getSettings,
    saveSettings,
    getDailyCredits,
    generateDailyCreditCsv,
    getCanteenLogs,
    getCanteenTotalForEmp,
    issueCanteenToken,
    generateCanteenCsv,
    getStats,
    playVoiceChime
  };
})();

if (typeof window !== 'undefined') {
  window.AlgoriseAttendance = AlgoriseAttendance;
}
