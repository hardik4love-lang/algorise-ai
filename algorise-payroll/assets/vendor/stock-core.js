/**
 * Algorise PeopleOS - Real-Time Textile Stock, Shrinkage & GST Job-Work Engine
 * Designed for Process House HRMS (Grey Inward, Dyeing/Chemical, Shrinkage Audit, Dispatch)
 */

const AlgoriseStock = (function() {
  const STORAGE_KEY_ITEMS = 'algorise_stock_items';
  const STORAGE_KEY_INWARD = 'algorise_stock_inward';
  const STORAGE_KEY_OUTWARD = 'algorise_stock_outward';
  const STORAGE_KEY_LOTS = 'algorise_jobwork_lots';

  const INITIAL_ITEMS = [
    { id: 'STK001', code: 'GREY-SIKKA-60', name: 'Grey Sikka Shirting (Weaver Lot 42)', category: 'Grey Fabric', unit: 'Meters', qty: 52000, minQty: 20000, rate: 40.00, location: 'Godown 1 (Rack A-12)' },
    { id: 'STK002', code: 'GREY-RAYON-14KG', name: '14kg Liva Fluid Rayon Grey', category: 'Grey Fabric', unit: 'Meters', qty: 35000, minQty: 15000, rate: 45.00, location: 'Godown 1 (Rack B-04)' },
    { id: 'STK003', code: 'GREY-COTTON-CAMB', name: '60x60 Cambric Pure Cotton Grey', category: 'Grey Fabric', unit: 'Meters', qty: 34000, minQty: 10000, rate: 55.00, location: 'Godown 2 (Rack C-01)' },
    { id: 'STK004', code: 'DYE-REACTIVE-BLUE', name: 'Reactive Blue RGB 133% (Dyeing Color)', category: 'Dyeing Chemical', unit: 'Kg', qty: 140, minQty: 200, rate: 900.00, location: 'Chemical Store (Bin 4)' },
    { id: 'STK005', code: 'CHEM-CAUSTIC-FLK', name: 'Caustic Soda Flakes Rayon Grade', category: 'Auxiliary Chemical', unit: 'Kg', qty: 1800, minQty: 1000, rate: 50.00, location: 'Chemical Yard (Bags)' },
    { id: 'STK006', code: 'CHEM-PEROXIDE-50', name: 'Hydrogen Peroxide 50% (Bleaching Agent)', category: 'Auxiliary Chemical', unit: 'Carboys', qty: 25, minQty: 30, rate: 2500.00, location: 'Acid Yard' },
    { id: 'STK007', code: 'FIN-SIKKA-DYED', name: 'Dyed Sikka Navy Blue (Grade A Finished)', category: 'Finished Goods', unit: 'Meters', qty: 24000, minQty: 5000, rate: 70.00, location: 'Folding Dept Rack 1' },
    { id: 'STK008', code: 'FIN-RAYON-PRINT', name: 'Screen Printed Rayon Floral (Grade A)', category: 'Finished Goods', unit: 'Meters', qty: 20500, minQty: 5000, rate: 80.00, location: 'Folding Dept Rack 3' },
    { id: 'STK009', code: 'FIN-CAMBRIC-WHT', name: 'Optical White Finished Cambric', category: 'Finished Goods', unit: 'Meters', qty: 27000, minQty: 6000, rate: 70.00, location: 'Folding Dept Rack 2' },
    { id: 'STK010', code: 'FOLD-PACK-ROLLS', name: 'Inspection Passed Fabric Rolls (Packed)', category: 'Dispatch Ready', unit: 'Rolls', qty: 350, minQty: 50, rate: 11142.00, location: 'Dispatch Bay 1' }
  ];

  const INITIAL_INWARD = [
    { id: 'GRN-2026-1042', date: '15 Dec 2026', party: 'R.K. Synthetics (Surat)', category: 'Grey Fabric', item: 'Grey Sikka Shirting', takas: 45, qty: 12500, unit: 'Meters', rate: 40.00, total: 500000.00, vehicle: 'GJ-05-BX-4122', challanNo: 'DC-RKS-881', movementType: 'Intra-State (EWB Exempt)', receivedBy: 'Nurzan Kumari' },
    { id: 'GRN-2026-1041', date: '14 Dec 2026', party: 'Jay Ambe Weaving Mills', category: 'Grey Fabric', item: '14kg Liva Fluid Rayon Grey', takas: 38, qty: 10400, unit: 'Meters', rate: 45.00, total: 468000.00, vehicle: 'GJ-19-V-8819', challanNo: 'DC-JAM-402', movementType: 'Intra-State (EWB Exempt)', receivedBy: 'Nurzan Kumari' },
    { id: 'GRN-2026-1040', date: '12 Dec 2026', party: 'Atul Colors & Chemicals Ltd', category: 'Dyeing Chemical', item: 'Reactive Blue RGB 133%', takas: 10, qty: 250, unit: 'Kg', rate: 900.00, total: 225000.00, vehicle: 'GJ-16-Z-1002', challanNo: 'INV-ATUL-119', movementType: 'B2B Purchase (EWB Verified)', receivedBy: 'Dheeraj Kumar Singh' },
    { id: 'GRN-2026-1039', date: '10 Dec 2026', party: 'Gujarat Alkalies & Chem (GACL)', category: 'Auxiliary Chemical', item: 'Caustic Soda Flakes', takas: 40, qty: 2000, unit: 'Kg', rate: 50.00, total: 100000.00, vehicle: 'GJ-06-AX-9911', challanNo: 'INV-GACL-554', movementType: 'B2B Purchase (EWB Verified)', receivedBy: 'Dheeraj Kumar Singh' }
  ];

  const INITIAL_OUTWARD = [
    { id: 'GP-2026-0891', date: '15 Dec 2026', buyer: 'Mahalaxmi Textile Traders (Ring Road, Surat)', item: 'Dyed Sikka Navy Blue', lots: 22, greyConsumed: 8820, qty: 8500, unit: 'Meters', vehicle: 'GJ-05-AT-7811', driver: 'Mukesh Bhai (9825100001)', dest: 'Radha Krishna Market, Surat', gstRule: 'Rule 55 Challan (Intra-State EWB Exempt)', status: 'Delivered' },
    { id: 'GP-2026-0890', date: '14 Dec 2026', buyer: 'Shree Kuberji Fashions (Surat)', item: 'Screen Printed Rayon Floral', lots: 18, greyConsumed: 7650, qty: 7200, unit: 'Meters', vehicle: 'GJ-05-BX-1120', driver: 'Raju Patel (9825100002)', dest: 'Millennium Market-2, Surat', gstRule: 'Rule 55 Challan (Intra-State EWB Exempt)', status: 'Delivered' },
    { id: 'GP-2026-0889', date: '12 Dec 2026', buyer: 'Vimal Cotton Agency (Bhiwandi, MH)', item: 'Optical White Finished Cambric', lots: 25, greyConsumed: 10450, qty: 10000, unit: 'Meters', vehicle: 'GJ-01-CZ-3344', driver: 'Dinesh Yadav (9825100003)', dest: 'Bhiwandi Textile Hub, Maharashtra', gstRule: 'Inter-State E-Way Bill #141299801122', status: 'Delivered' }
  ];

  // Job-work Lot Shrinkage & Section 143(3) 365-Day Aging Ledger
  const INITIAL_LOTS = [
    { lotId: 'LOT-JMF-402', weaver: 'R.K. Synthetics (Surat)', quality: 'Polyester Sikka Shirting', greyMeters: 12500, finishedMeters: 12050, fentsMeters: 110, normalLimitPct: 4.0, ageDays: 14, challanNo: 'DC-RKS-881', stage: 'Folding Complete' },
    { lotId: 'LOT-JMF-401', weaver: 'Jay Ambe Weaving Mills', quality: '14kg Liva Fluid Rayon', greyMeters: 10400, finishedMeters: 9790, fentsMeters: 85, normalLimitPct: 6.5, ageDays: 22, challanNo: 'DC-JAM-402', stage: 'Stenter & Folding' },
    { lotId: 'LOT-JMF-318', weaver: 'Navrang Looms (Pandesara)', quality: '60x60 Cambric Cotton', greyMeters: 8200, finishedMeters: 7600, fentsMeters: 60, normalLimitPct: 5.0, ageDays: 294, challanNo: 'DC-NAV-109', stage: 'Dispatch Pending (Sec 143 Alert)' }
  ];

  function getItems() {
    try {
      const data = localStorage.getItem(STORAGE_KEY_ITEMS);
      if (data) return JSON.parse(data);
    } catch(e) {}
    localStorage.setItem(STORAGE_KEY_ITEMS, JSON.stringify(INITIAL_ITEMS));
    return INITIAL_ITEMS;
  }

  function saveItems(items) {
    localStorage.setItem(STORAGE_KEY_ITEMS, JSON.stringify(items));
  }

  function getInward() {
    try {
      const data = localStorage.getItem(STORAGE_KEY_INWARD);
      if (data) return JSON.parse(data);
    } catch(e) {}
    localStorage.setItem(STORAGE_KEY_INWARD, JSON.stringify(INITIAL_INWARD));
    return INITIAL_INWARD;
  }

  function addInward(record) {
    const list = getInward();
    list.unshift(record);
    localStorage.setItem(STORAGE_KEY_INWARD, JSON.stringify(list));

    const items = getItems();
    const item = items.find(i => i.name.toLowerCase().includes(record.item.toLowerCase()) || i.code.toLowerCase() === record.item.toLowerCase());
    if (item) {
      item.qty += Number(record.qty);
      saveItems(items);
    }
    return list;
  }

  function getOutward() {
    try {
      const data = localStorage.getItem(STORAGE_KEY_OUTWARD);
      if (data) return JSON.parse(data);
    } catch(e) {}
    localStorage.setItem(STORAGE_KEY_OUTWARD, JSON.stringify(INITIAL_OUTWARD));
    return INITIAL_OUTWARD;
  }

  function addOutward(record) {
    const list = getOutward();
    list.unshift(record);
    localStorage.setItem(STORAGE_KEY_OUTWARD, JSON.stringify(list));

    const items = getItems();
    const item = items.find(i => i.name.toLowerCase().includes(record.item.toLowerCase()) || i.code.toLowerCase() === record.item.toLowerCase());
    if (item) {
      item.qty = Math.max(0, item.qty - Number(record.qty));
      saveItems(items);
    }
    return list;
  }

  function getJobWorkLots() {
    try {
      const data = localStorage.getItem(STORAGE_KEY_LOTS);
      if (data) return JSON.parse(data);
    } catch(e) {}
    localStorage.setItem(STORAGE_KEY_LOTS, JSON.stringify(INITIAL_LOTS));
    return INITIAL_LOTS;
  }

  function evaluateLotShrinkage(lot) {
    const netOut = Number(lot.finishedMeters || 0) + Number(lot.fentsMeters || 0);
    const grey = Number(lot.greyMeters || 1);
    const lossMeters = Math.max(0, grey - netOut);
    const shrinkagePct = Number(((lossMeters / grey) * 100).toFixed(2));
    const isAbnormalLoss = shrinkagePct > Number(lot.normalLimitPct || 5.0);
    const isSec143Warning = Number(lot.ageDays || 0) >= 270;
    return { ...lot, lossMeters, shrinkagePct, isAbnormalLoss, isSec143Warning };
  }

  function getSummary() {
    const items = getItems();
    const lots = getJobWorkLots().map(evaluateLotShrinkage);
    let totalGreyMeters = 0;
    let totalChemicalKg = 0;
    let totalFinishedMeters = 0;
    let totalValuation = 0;
    let lowStockCount = 0;

    items.forEach(i => {
      totalValuation += (i.qty * i.rate);
      if (i.category === 'Grey Fabric') totalGreyMeters += i.qty;
      else if (i.category.includes('Chemical')) totalChemicalKg += i.qty;
      else if (i.category === 'Finished Goods') totalFinishedMeters += i.qty;
      if (i.qty <= i.minQty) lowStockCount++;
    });

    const sec143Alerts = lots.filter(l => l.isSec143Warning).length;
    const avgShrinkagePct = lots.length
      ? Number((lots.reduce((a, b) => a + b.shrinkagePct, 0) / lots.length).toFixed(2))
      : 4.1;

    return {
      totalGreyMeters,
      totalChemicalKg,
      totalFinishedMeters,
      totalValuation,
      lowStockCount,
      sec143Alerts,
      avgShrinkagePct,
      totalSKUs: items.length
    };
  }

  function exportFullJsonBackup() {
    return JSON.stringify({
      exportedAt: new Date().toISOString(),
      unit: 'JMFU2-Tantithaiya',
      items: getItems(),
      inward: getInward(),
      outward: getOutward(),
      jobWorkLots: getJobWorkLots()
    }, null, 2);
  }

  return {
    getItems,
    saveItems,
    getInward,
    addInward,
    getOutward,
    addOutward,
    getJobWorkLots,
    evaluateLotShrinkage,
    getSummary,
    exportFullJsonBackup
  };
})();

if (typeof window !== 'undefined') {
  window.AlgoriseStock = AlgoriseStock;
}
