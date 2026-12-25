/**
 * Algorise BooksOS — Pure Offline Code 128B Vector Barcode & Universal Label Print Studio
 * Supports all commercial A4 sticker sheets (12/24/40/65/84-Up), thermal roll sizes
 * (38x25, 50x25, 50x38, 75x50, 100x50, 100x150mm, 2-Up, 3-Up, Jewellery butterfly tags),
 * and fully custom millimeter/inch label dimensions with saved shop profiles & @page print CSS.
 */
(function (root) {
  "use strict";

  const CUSTOM_PRESETS_KEY = "booksos_custom_barcode_presets_v1";
  const STYLE_TAG_ID = "barcodePrintPageStyle";

  // Standard Code 128 bar/space widths (indices 0..105 -> 11 modules each; 106 = STOP -> 13 modules)
  const CODE128_PATTERNS = [
    "212222","222122","222221","121223","121322","131222","122213","122312","132212","221213",
    "221312","231212","112232","122132","122231","113222","123122","123221","223211","221132",
    "221231","213212","223112","312131","311222","321122","321221","312212","322112","322211",
    "212123","212321","232121","111323","131123","131321","112313","132113","132311","211313",
    "231113","231311","112133","112331","132131","113123","113321","133121","313121","211331",
    "231131","213113","213311","213131","311123","311321","331121","312113","312311","332111",
    "314111","221411","431111","111224","111422","121124","121421","141122","141221","112214",
    "112412","122114","122411","142112","142211","241211","221114","413111","241112","134111",
    "111242","121142","121241","114212","124112","124211","411212","421112","421211","212141",
    "214121","412121","111143","111341","131141","114113","114311","411113","411311","113141",
    "114131","311141","411131","211412","211214","211232","2331112"
  ];

  const PRESETS = {
    // A4 Sticker Sheets (210 x 297 mm)
    A4_12: {
      id: "A4_12", group: "A4", paperMode: "A4", thermal: false,
      label: "A4 Large Box / Carton (12 Labels · 3×4 · 63.5×72 mm)",
      cols: 3, labelW: 63.5, labelH: 72, gapX: 2.5, gapY: 2.5, marginTop: 4.5, marginSide: 7, barMm: 14, layout: "shipping"
    },
    A4_24: {
      id: "A4_24", group: "A4", paperMode: "A4", thermal: false,
      label: "A4 Sticker Sheet (24 Labels · 3×8 · 64×34 mm)",
      cols: 3, labelW: 64, labelH: 34, gapX: 2.5, gapY: 2.5, marginTop: 11, marginSide: 6.5, barMm: 9.5, layout: "standard"
    },
    A4_40: {
      id: "A4_40", group: "A4", paperMode: "A4", thermal: false,
      label: "A4 Medium Retail / Garment (40 Labels · 4×10 · 48.5×25.4 mm)",
      cols: 4, labelW: 48.5, labelH: 25.4, gapX: 2, gapY: 2, marginTop: 11, marginSide: 5, barMm: 7.5, layout: "compact"
    },
    A4_65: {
      id: "A4_65", group: "A4", paperMode: "A4", thermal: false,
      label: "A4 Dense Pharmacy / Nova ST-65 (65 Labels · 5×13 · 38.1×21.2 mm)",
      cols: 5, labelW: 38.1, labelH: 21.2, gapX: 2, gapY: 0.5, marginTop: 10.5, marginSide: 5.5, barMm: 6.2, layout: "micro"
    },
    A4_84: {
      id: "A4_84", group: "A4", paperMode: "A4", thermal: false,
      label: "A4 Mini Micro Tags (84 Labels · 6×14 · 32×18 mm)",
      cols: 6, labelW: 32, labelH: 18, gapX: 1.5, gapY: 1.5, marginTop: 12, marginSide: 5, barMm: 5.2, layout: "micro"
    },

    // Thermal Label Rolls (TSC / Zebra / TVS / Argox / Xprinter)
    TH_3825: {
      id: "TH_3825", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal Roll 38 × 25 mm (1-Up · Kirana / Pharma)",
      cols: 1, labelW: 38, labelH: 25, gapX: 0, gapY: 2, marginTop: 0, marginSide: 0, barMm: 7.5, layout: "compact"
    },
    TH_2UP: {
      id: "TH_2UP", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal 2-Up Roll (38 × 25 mm × 2 · 78 mm)",
      cols: 2, labelW: 38, labelH: 25, gapX: 2, gapY: 2, marginTop: 0, marginSide: 0, barMm: 7.5, layout: "compact"
    },
    TH_5025: {
      id: "TH_5025", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal Roll 50 × 25 mm (1-Up · India Standard / 2\"×1\")",
      cols: 1, labelW: 50, labelH: 25, gapX: 0, gapY: 2, marginTop: 0, marginSide: 0, barMm: 8, layout: "compact"
    },
    TH_5025_2UP: {
      id: "TH_5025_2UP", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal 2-Up Wide Roll (50 × 25 mm × 2 · 102 mm)",
      cols: 2, labelW: 50, labelH: 25, gapX: 2, gapY: 2, marginTop: 0, marginSide: 0, barMm: 8, layout: "compact"
    },
    TH_5038: {
      id: "TH_5038", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal Roll 50 × 38 mm (2\"×1.5\" Apparel Hangtag)",
      cols: 1, labelW: 50, labelH: 38, gapX: 0, gapY: 3, marginTop: 0, marginSide: 0, barMm: 10.5, layout: "standard"
    },
    TH_7550: {
      id: "TH_7550", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal Roll 75 × 50 mm (3\"×2\" Warehouse / Bundle)",
      cols: 1, labelW: 75, labelH: 50, gapX: 0, gapY: 3, marginTop: 0, marginSide: 0, barMm: 13.5, layout: "standard"
    },
    TH_10050: {
      id: "TH_10050", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal Roll 100 × 50 mm (4\"×2\" Carton / Bale)",
      cols: 1, labelW: 100, labelH: 50, gapX: 0, gapY: 3, marginTop: 0, marginSide: 0, barMm: 15, layout: "shipping"
    },
    TH_100150: {
      id: "TH_100150", group: "THERMAL", paperMode: "ROLL", thermal: true,
      label: "Thermal Roll 100 × 150 mm (4\"×6\" Shipping Waybill)",
      cols: 1, labelW: 100, labelH: 150, gapX: 0, gapY: 4, marginTop: 0, marginSide: 0, barMm: 24, layout: "shipping"
    },

    // Special Jewellery / Optical / Multi-Up Micro Rolls
    TH_JEWEL_8012: {
      id: "TH_JEWEL_8012", group: "SPECIAL", paperMode: "ROLL", thermal: true,
      label: "Jewellery Butterfly / Dumbbell Tag (80 × 12 mm Roll)",
      cols: 1, labelW: 80, labelH: 12, gapX: 0, gapY: 2, marginTop: 0, marginSide: 0, barMm: 6.2, layout: "butterfly"
    },
    TH_3UP_2515: {
      id: "TH_3UP_2515", group: "SPECIAL", paperMode: "ROLL", thermal: true,
      label: "Thermal 3-Up Micro Roll (25 × 15 mm × 3 · Optical/Cable)",
      cols: 3, labelW: 25, labelH: 15, gapX: 2, gapY: 2, marginTop: 0, marginSide: 0, barMm: 5.2, layout: "micro"
    },
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function clampNum(v, min, max, fallback) {
    const n = Number(v);
    if (!Number.isFinite(n)) return fallback;
    return Math.min(max, Math.max(min, n));
  }

  function round1(n) {
    return Math.round(Number(n) * 10) / 10;
  }

  function loadSavedCustomPresets() {
    try {
      const raw = root.localStorage ? root.localStorage.getItem(CUSTOM_PRESETS_KEY) : null;
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr.filter((x) => x && x.id && x.labelW && x.labelH) : [];
    } catch (_err) {
      return [];
    }
  }

  function persistSavedCustomPresets(list) {
    try {
      if (root.localStorage) {
        root.localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(list.slice(0, 20)));
      }
    } catch (_err) {
      // Ignore quota errors in private mode
    }
  }

  function sanitizeBarcodeText(raw) {
    const cleaned = String(raw || "")
      .replace(/[^\x20-\x7E]/g, "")
      .trim()
      .slice(0, 32);
    return cleaned || "890100000001";
  }

  function deriveItemBarcodeCode(item, fallbackIdx = 1) {
    if (item && String(item.barcode || "").trim()) {
      return sanitizeBarcodeText(item.barcode);
    }
    const hsn = String((item && item.hsn_code) || "SKU").replace(/[^A-Za-z0-9]/g, "").slice(0, 4) || "SKU";
    const slug = String((item && item.name) || "ITEM")
      .toUpperCase()
      .replace(/[^A-Z0-9]/g, "")
      .slice(0, 4) || "ITEM";
    return `BK${hsn}${slug}${String(fallbackIdx).padStart(2, "0")}`;
  }

  function generateAutoBarcode(name, hsnCode) {
    const hsn = String(hsnCode || "5407").replace(/\D/g, "").slice(0, 4).padStart(4, "0");
    const prefix = "890" + hsn;
    let hash = 0;
    const seed = String(name || "") + "|" + Date.now().toString(36);
    for (let i = 0; i < seed.length; i++) hash = ((hash * 31) + seed.charCodeAt(i)) % 100000;
    const body12 = (prefix + String(hash).padStart(5, "0")).slice(0, 12);
    let sum = 0;
    for (let i = 0; i < 12; i++) {
      sum += Number(body12[i]) * (i % 2 === 0 ? 1 : 3);
    }
    const check = (10 - (sum % 10)) % 10;
    return body12 + String(check);
  }

  function encodeCode128B(text) {
    const safe = sanitizeBarcodeText(text);
    const values = [104]; // Start Code B
    let checksum = 104;
    for (let i = 0; i < safe.length; i++) {
      const codeVal = safe.charCodeAt(i) - 32;
      values.push(codeVal);
      checksum += codeVal * (i + 1);
    }
    values.push(checksum % 103);
    values.push(106); // Stop pattern
    return { text: safe, codes: values, patterns: values.map((v) => CODE128_PATTERNS[v]) };
  }

  function renderBarcodeSvg(rawText, opts = {}) {
    const encoded = encodeCode128B(rawText);
    const quiet = Number(opts.quietModules ?? 10);
    const barHeight = Number(opts.height ?? 38);
    let totalModules = quiet * 2;
    for (const pat of encoded.patterns) {
      for (let i = 0; i < pat.length; i++) totalModules += Number(pat[i]);
    }
    const rects = [];
    let x = quiet;
    for (const pat of encoded.patterns) {
      for (let i = 0; i < pat.length; i++) {
        const w = Number(pat[i]);
        if (i % 2 === 0) {
          rects.push(`<rect x="${x}" y="0" width="${w}" height="${barHeight}" fill="#000000"/>`);
        }
        x += w;
      }
    }
    const maxW = opts.widthAttr ? ` width="${esc(opts.widthAttr)}"` : "";
    let heightStyle = `height:${barHeight}px;`;
    if (opts.heightMm) heightStyle = `height:${round1(opts.heightMm)}mm;`;
    else if (opts.heightPx) heightStyle = `height:${Number(opts.heightPx)}px;`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${totalModules} ${barHeight}" preserveAspectRatio="none" shape-rendering="crispEdges"${maxW} style="display:block;width:100%;${heightStyle}max-width:100%;background:#FFFFFF;" aria-label="Barcode ${esc(encoded.text)}">${rects.join("")}</svg>`;
  }

  let studioState = {
    companyName: "Algorise BooksOS",
    preset: "A4_24",
    unit: "mm",
    showDimPanel: false,
    custom: {
      paperMode: "ROLL",
      cols: 1,
      labelW: 50,
      labelH: 25,
      gapX: 2,
      gapY: 2,
      marginTop: 0,
      marginSide: 0,
      barMm: 8,
      layout: "auto",
    },
    showCompany: true,
    showPrice: true,
    showHsnUnit: true,
    showCutBorder: true,
    rows: [],
  };

  function resolveLayoutKind(spec) {
    if (spec.layout && spec.layout !== "auto") return spec.layout;
    if (spec.labelH <= 16 && spec.labelW >= 55) return "butterfly";
    if (spec.labelH <= 21 || spec.labelW <= 35) return "micro";
    if (spec.labelH <= 30) return "compact";
    if (spec.labelH >= 56 || spec.labelW >= 90) return "shipping";
    return "standard";
  }

  function findPresetById(id) {
    if (PRESETS[id]) return PRESETS[id];
    return loadSavedCustomPresets().find((p) => p.id === id) || null;
  }

  function getActiveSpec() {
    if (studioState.preset === "CUSTOM") {
      const c = studioState.custom;
      const thermal = c.paperMode === "ROLL";
      const labelW = clampNum(c.labelW, 12, 220, 50);
      const labelH = clampNum(c.labelH, 8, 297, 25);
      const cols = Math.round(clampNum(c.cols, 1, 10, 1));
      const maxBar = Math.max(4, round1(labelH * 0.65));
      const barMm = clampNum(c.barMm, 4, maxBar, round1(Math.min(18, labelH * 0.34)));
      return {
        id: "CUSTOM",
        paperMode: c.paperMode,
        thermal,
        cols,
        labelW,
        labelH,
        gapX: clampNum(c.gapX, 0, 20, 2),
        gapY: clampNum(c.gapY, 0, 20, 2),
        marginTop: clampNum(c.marginTop, 0, 30, thermal ? 0 : 10),
        marginSide: clampNum(c.marginSide, 0, 30, thermal ? 0 : 5),
        barMm,
        layout: resolveLayoutKind({ labelW, labelH, layout: c.layout || "auto" }),
      };
    }
    const p = findPresetById(studioState.preset) || PRESETS.A4_24;
    return {
      ...p,
      thermal: p.paperMode === "ROLL" || Boolean(p.thermal),
      layout: resolveLayoutKind(p),
    };
  }

  function syncCustomFromPreset(presetId) {
    const p = findPresetById(presetId);
    if (!p) return;
    studioState.custom = {
      paperMode: p.paperMode || (p.thermal ? "ROLL" : "A4"),
      cols: Number(p.cols || 1),
      labelW: Number(p.labelW || 50),
      labelH: Number(p.labelH || 25),
      gapX: Number(p.gapX ?? 2),
      gapY: Number(p.gapY ?? 2),
      marginTop: Number(p.marginTop ?? 0),
      marginSide: Number(p.marginSide ?? 0),
      barMm: Number(p.barMm || 8),
      layout: p.layout || "auto",
    };
  }

  function syncPrintPageStyle(spec) {
    if (typeof document === "undefined" || !document.head) return;
    let st = document.getElementById(STYLE_TAG_ID);
    if (!st) {
      st = document.createElement("style");
      st.id = STYLE_TAG_ID;
      document.head.appendChild(st);
    }
    const totalW = round1(spec.cols * spec.labelW + Math.max(0, spec.cols - 1) * spec.gapX);
    if (spec.thermal) {
      st.textContent = `
        @media print {
          @page { size: ${totalW}mm ${round1(spec.labelH)}mm; margin: 0; }
          html, body, #printSheetDialog, #printSheetContent, #barcodePreviewSheetWrap {
            margin: 0 !important;
            padding: 0 !important;
            width: ${totalW}mm !important;
          }
          .barcode-sheet-grid.is-thermal-roll {
            width: ${totalW}mm !important;
            grid-auto-rows: ${round1(spec.labelH)}mm !important;
            column-gap: ${round1(spec.gapX)}mm !important;
            row-gap: 0 !important;
            margin: 0 !important;
          }
        }
      `;
    } else {
      st.textContent = `
        @media print {
          @page { size: A4 portrait; margin: ${round1(spec.marginTop)}mm ${round1(spec.marginSide)}mm; }
          .barcode-sheet-grid.is-a4-sheet {
            width: auto !important;
            grid-template-columns: repeat(${spec.cols}, ${round1(spec.labelW)}mm) !important;
            grid-auto-rows: ${round1(spec.labelH)}mm !important;
            column-gap: ${round1(spec.gapX)}mm !important;
            row-gap: ${round1(spec.gapY)}mm !important;
            justify-content: start !important;
          }
        }
      `;
    }
  }

  function clearPrintPageStyle() {
    if (typeof document !== "undefined") {
      document.getElementById(STYLE_TAG_ID)?.remove();
    }
  }

  function renderSingleLabelCell(row, idx, spec, svg, borderCss) {
    const it = row.item || {};
    const code = sanitizeBarcodeText(row.code || deriveItemBarcodeCode(it, idx + 1));
    const sell = Number(it.selling_rate || 0).toFixed(2);
    const unit = it.base_unit || "Pcs";
    const hsn = it.hsn_code || "";
    const gst = it.gst_rate ?? 5;
    const wCss = `${round1(spec.labelW)}mm`;
    const hCss = `${round1(spec.labelH)}mm`;
    const itemName = esc(it.name || code);

    if (spec.layout === "butterfly") {
      return `
        <div class="bc-label-cell is-butterfly" style="box-sizing:border-box;width:${wCss};height:${hCss};background:#FFFFFF;color:#0F172A;border:${borderCss};border-radius:2px;padding:0.8mm 1.5mm;display:grid;grid-template-columns:1fr 1fr;gap:2mm;align-items:center;break-inside:avoid;page-break-inside:avoid;overflow:hidden;">
          <div style="min-width:0;display:flex;flex-direction:column;justify-content:center;">
            ${studioState.showCompany ? `<div style="font-size:6px;font-weight:700;text-transform:uppercase;color:#334155;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(studioState.companyName)}</div>` : ""}
            <div style="font-size:7px;font-weight:800;line-height:1.1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${itemName}</div>
            <div style="font-size:6.5px;font-weight:700;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;">${studioState.showPrice ? `MRP ₹${sell}` : esc(code)}${studioState.showHsnUnit && hsn ? ` · HSN ${esc(hsn)}` : ""}</div>
          </div>
          <div style="min-width:0;display:flex;flex-direction:column;justify-content:center;">
            <div>${svg}</div>
            <div style="font-size:6px;font-weight:700;text-align:center;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(code)}</div>
          </div>
        </div>
      `;
    }

    const isMicro = spec.layout === "micro";
    const isCompact = spec.layout === "compact";
    const isShipping = spec.layout === "shipping";
    const isTallShip = isShipping && spec.labelH >= 80;
    const padCss = isMicro ? "1mm 1.4mm" : isCompact ? "1.4mm 2mm" : isTallShip ? "5mm" : isShipping ? "3mm 4mm" : "2mm 2.5mm";
    const titleSize = isMicro ? "7px" : isCompact ? "8.5px" : isTallShip ? "16px" : isShipping ? "12.5px" : "10px";
    const companySize = isMicro ? "6px" : isCompact ? "7px" : isTallShip ? "11px" : isShipping ? "9px" : "7.5px";
    const metaSize = isMicro ? "6.5px" : isCompact ? "7.8px" : isTallShip ? "13.5px" : isShipping ? "11px" : "8.8px";
    const showTopCompany = studioState.showCompany && (!isMicro || spec.labelH >= 19);
    const showBottomHsn = studioState.showHsnUnit && hsn && (!isMicro || spec.labelH >= 20);

    if (isTallShip) {
      return `
        <div class="bc-label-cell is-tall-shipping" style="box-sizing:border-box;width:${wCss};height:${hCss};background:#FFFFFF;color:#0F172A;border:${borderCss};border-radius:3px;padding:${padCss};display:flex;flex-direction:column;justify-content:space-between;break-inside:avoid;page-break-inside:avoid;overflow:hidden;">
          <div style="border-bottom:1.5px solid #0F172A;padding-bottom:3mm;">
            ${showTopCompany ? `<div style="font-size:${companySize};font-weight:800;text-transform:uppercase;letter-spacing:0.06em;color:#334155;margin-bottom:1mm;">${esc(studioState.companyName)}</div>` : ""}
            <div style="font-size:${titleSize};font-weight:800;line-height:1.2;">${itemName}</div>
            ${showBottomHsn ? `<div style="font-size:10.5px;color:#475569;margin-top:1.5mm;">HSN: ${esc(hsn)} · GST ${esc(gst)}% · Unit: ${esc(unit)}</div>` : ""}
          </div>
          <div style="padding:4mm 2mm;border:1px solid #CBD5E1;border-radius:3px;background:#FFFFFF;">
            ${svg}
            <div style="margin-top:2mm;text-align:center;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;font-size:14px;font-weight:800;letter-spacing:0.08em;">${esc(code)}</div>
          </div>
          <div style="border-top:1.5px solid #0F172A;padding-top:3mm;display:flex;justify-content:space-between;align-items:baseline;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;font-size:${metaSize};">
            <span style="font-weight:700;">SKU: ${esc(code)}</span>
            ${studioState.showPrice ? `<span style="font-weight:800;font-size:15px;">MRP ₹${sell}/${esc(unit)}</span>` : ""}
          </div>
        </div>
      `;
    }

    return `
      <div class="bc-label-cell" style="box-sizing:border-box;width:${wCss};height:${hCss};background:#FFFFFF;color:#0F172A;border:${borderCss};border-radius:2px;padding:${padCss};display:flex;flex-direction:column;justify-content:space-between;break-inside:avoid;page-break-inside:avoid;overflow:hidden;">
        <div>
          ${showTopCompany ? `<div style="font-size:${companySize};font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:#334155;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(studioState.companyName)}</div>` : ""}
          <div style="font-size:${titleSize};font-weight:800;line-height:1.15;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${itemName}</div>
        </div>
        <div style="margin:0.6mm 0;">${svg}</div>
        <div>
          <div style="display:flex;justify-content:space-between;align-items:baseline;gap:3px;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;font-size:${metaSize};">
            <span style="font-weight:700;letter-spacing:0.03em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(code)}</span>
            ${studioState.showPrice ? `<span style="font-weight:800;white-space:nowrap;">${isMicro ? `₹${sell}` : `MRP ₹${sell}${studioState.showHsnUnit ? `/${esc(unit)}` : ""}`}</span>` : ""}
          </div>
          ${showBottomHsn ? `<div style="font-size:${isShipping ? "9px" : "7px"};color:#475569;line-height:1.1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">HSN: ${esc(hsn)} · GST ${esc(gst)}%${isShipping && studioState.showHsnUnit ? ` · Unit: ${esc(unit)}` : ""}</div>` : ""}
        </div>
      </div>
    `;
  }

  function buildLabelsHtml() {
    const spec = getActiveSpec();
    syncPrintPageStyle(spec);

    const labels = [];
    const quietModules = spec.labelW <= 30 ? 8 : 10;
    const borderCss = studioState.showCutBorder ? "1px dashed #94A3B8" : "1px solid transparent";

    studioState.rows.forEach((row, idx) => {
      const qty = Math.max(0, Math.min(200, Math.floor(Number(row.copies || 0))));
      if (!qty) return;
      const code = sanitizeBarcodeText(row.code || deriveItemBarcodeCode(row.item, idx + 1));
      const svg = renderBarcodeSvg(code, { heightMm: spec.barMm, quietModules });
      for (let c = 0; c < qty; c++) {
        labels.push(renderSingleLabelCell(row, idx, spec, svg, borderCss));
      }
    });

    if (!labels.length) {
      return '<div style="padding:24px;text-align:center;color:#64748B;">Set copy count &gt; 0 on at least one stock item above to preview printable barcode stickers.</div>';
    }

    const totalW = round1(spec.cols * spec.labelW + Math.max(0, spec.cols - 1) * spec.gapX);
    const gridStyle = spec.thermal
      ? `width:${totalW}mm;margin:0 auto;display:grid;grid-template-columns:repeat(${spec.cols}, ${round1(spec.labelW)}mm);grid-auto-rows:${round1(spec.labelH)}mm;column-gap:${round1(spec.gapX)}mm;row-gap:${round1(spec.gapY)}mm;background:#FFFFFF;`
      : `width:${totalW}mm;max-width:100%;margin:0 auto;display:grid;grid-template-columns:repeat(${spec.cols}, ${round1(spec.labelW)}mm);grid-auto-rows:${round1(spec.labelH)}mm;column-gap:${round1(spec.gapX)}mm;row-gap:${round1(spec.gapY)}mm;background:#FFFFFF;`;

    return `<div class="barcode-sheet-grid ${spec.thermal ? "is-thermal-roll" : "is-a4-sheet"}" style="${gridStyle}">${labels.join("")}</div>`;
  }

  function formatDisplayDim(mmVal) {
    const v = studioState.unit === "in" ? Number(mmVal) / 25.4 : Number(mmVal);
    return studioState.unit === "in" ? String(Math.round(v * 100) / 100) : String(round1(v));
  }

  function buildActiveSummaryText(spec) {
    const modeLabel = spec.thermal ? `Thermal Roll (${round1(spec.cols * spec.labelW + Math.max(0, spec.cols - 1) * spec.gapX)}×${round1(spec.labelH)} mm feed)` : `A4 Sheet (Margins ${round1(spec.marginTop)}/${round1(spec.marginSide)} mm)`;
    return `${round1(spec.labelW)} × ${round1(spec.labelH)} mm (${round1(spec.labelW / 25.4)}×${round1(spec.labelH / 25.4)} in) · ${spec.cols}-Up · Gap ${round1(spec.gapX)}/${round1(spec.gapY)} mm · ${modeLabel}`;
  }

  function buildPresetSelectOptionsHtml() {
    const a4Opts = Object.values(PRESETS).filter((p) => p.group === "A4")
      .map((p) => `<option value="${esc(p.id)}" ${studioState.preset === p.id ? "selected" : ""}>${esc(p.label)}</option>`).join("");
    const thOpts = Object.values(PRESETS).filter((p) => p.group === "THERMAL")
      .map((p) => `<option value="${esc(p.id)}" ${studioState.preset === p.id ? "selected" : ""}>${esc(p.label)}</option>`).join("");
    const spOpts = Object.values(PRESETS).filter((p) => p.group === "SPECIAL")
      .map((p) => `<option value="${esc(p.id)}" ${studioState.preset === p.id ? "selected" : ""}>${esc(p.label)}</option>`).join("");
    const saved = loadSavedCustomPresets();
    const savedOpts = saved.map((p) => `<option value="${esc(p.id)}" ${studioState.preset === p.id ? "selected" : ""}>Saved: ${esc(p.label)} (${round1(p.labelW)}×${round1(p.labelH)} mm · ${p.cols}-Up)</option>`).join("");

    return `
      <optgroup label="A4 Sticker Sheets (210 × 297 mm · Inkjet / Laser)">${a4Opts}</optgroup>
      <optgroup label="Thermal Label Rolls (TSC / Zebra / TVS / Argox)">${thOpts}</optgroup>
      <optgroup label="Jewellery, Optical &amp; Multi-Up Micro Rolls">${spOpts}</optgroup>
      <optgroup label="Custom Physical Dimensions">${savedOpts}<option value="CUSTOM" ${studioState.preset === "CUSTOM" ? "selected" : ""}>Custom Any Size (Enter Width × Height in mm / inch)…</option></optgroup>
    `;
  }

  function renderDimensionControlsHtml(spec) {
    const isCustom = studioState.preset === "CUSTOM";
    const isSaved = loadSavedCustomPresets().some((p) => p.id === studioState.preset);
    const step = studioState.unit === "in" ? "0.05" : "0.5";
    const unitTag = studioState.unit === "in" ? "in" : "mm";

    return `
      <div id="bcCustomSizeBox" class="${studioState.showDimPanel || isCustom ? "" : "hidden"}" style="background:var(--bg-surface);color:var(--text-primary);border:1px solid var(--border-strong);border-radius:7px;padding:10px 12px;display:flex;flex-direction:column;gap:8px;">
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:space-between;">
          <div style="font-size:11.5px;font-weight:700;color:var(--text-primary);">Custom Physical Dimensions &amp; Roll Calibration</div>
          <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;">
            <span style="font-size:10.5px;color:var(--text-muted);">Quick Sizes:</span>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(38.1,25.4,1,'ROLL')" class="btn btn-xs">1.5×1"</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(50.8,25.4,1,'ROLL')" class="btn btn-xs">2×1"</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(50.8,38.1,1,'ROLL')" class="btn btn-xs">2×1.5"</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(76.2,50.8,1,'ROLL')" class="btn btn-xs">3×2"</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(101.6,50.8,1,'ROLL')" class="btn btn-xs">4×2"</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(101.6,152.4,1,'ROLL')" class="btn btn-xs">4×6"</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._applyQuickDim(80,12,1,'ROLL','butterfly')" class="btn btn-xs">Jewellery Tag</button>
          </div>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(108px,1fr));gap:8px;align-items:end;">
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Media Type</label>
            <select id="bcPaperMode" onchange="window.BooksBarcode && window.BooksBarcode._setCustomField('paperMode', this.value)" style="padding:5px 6px;font-size:11.5px;">
              <option value="ROLL" ${spec.paperMode === "ROLL" ? "selected" : ""}>Thermal Roll</option>
              <option value="A4" ${spec.paperMode === "A4" ? "selected" : ""}>A4 Sheet</option>
            </select>
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Unit</label>
            <select id="bcUnitSelect" onchange="window.BooksBarcode && window.BooksBarcode._setUnit(this.value)" style="padding:5px 6px;font-size:11.5px;">
              <option value="mm" ${studioState.unit === "mm" ? "selected" : ""}>mm</option>
              <option value="in" ${studioState.unit === "in" ? "selected" : ""}>inch</option>
            </select>
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Width (${unitTag})</label>
            <input type="number" id="bcCustomW" step="${step}" min="0.4" value="${esc(formatDisplayDim(spec.labelW))}" oninput="window.BooksBarcode && window.BooksBarcode._setCustomDim('labelW', this.value)" class="num" style="padding:5px 6px;font-size:11.5px;" />
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Height (${unitTag})</label>
            <input type="number" id="bcCustomH" step="${step}" min="0.3" value="${esc(formatDisplayDim(spec.labelH))}" oninput="window.BooksBarcode && window.BooksBarcode._setCustomDim('labelH', this.value)" class="num" style="padding:5px 6px;font-size:11.5px;" />
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Cols (Up)</label>
            <input type="number" id="bcCustomCols" min="1" max="10" value="${Number(spec.cols)}" oninput="window.BooksBarcode && window.BooksBarcode._setCustomField('cols', Number(this.value))" class="num" style="padding:5px 6px;font-size:11.5px;" />
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Gap X (mm)</label>
            <input type="number" id="bcCustomGapX" step="0.5" min="0" max="20" value="${round1(spec.gapX)}" oninput="window.BooksBarcode && window.BooksBarcode._setCustomField('gapX', Number(this.value))" class="num" style="padding:5px 6px;font-size:11.5px;" />
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Gap Y (mm)</label>
            <input type="number" id="bcCustomGapY" step="0.5" min="0" max="20" value="${round1(spec.gapY)}" oninput="window.BooksBarcode && window.BooksBarcode._setCustomField('gapY', Number(this.value))" class="num" style="padding:5px 6px;font-size:11.5px;" />
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Margin T/S (mm)</label>
            <div style="display:flex;gap:3px;">
              <input type="number" id="bcCustomMarginT" step="0.5" min="0" max="30" value="${round1(spec.marginTop)}" title="Top Margin mm" oninput="window.BooksBarcode && window.BooksBarcode._setCustomField('marginTop', Number(this.value))" class="num" style="padding:5px 4px;font-size:11px;width:50%;" />
              <input type="number" id="bcCustomMarginS" step="0.5" min="0" max="30" value="${round1(spec.marginSide)}" title="Left/Right Margin mm" oninput="window.BooksBarcode && window.BooksBarcode._setCustomField('marginSide', Number(this.value))" class="num" style="padding:5px 4px;font-size:11px;width:50%;" />
            </div>
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Bar H (mm)</label>
            <input type="number" id="bcCustomBarMm" step="0.5" min="4" max="40" value="${round1(spec.barMm)}" oninput="window.BooksBarcode && window.BooksBarcode._setCustomField('barMm', Number(this.value))" class="num" style="padding:5px 6px;font-size:11.5px;" />
          </div>
          <div>
            <label style="display:block;font-size:10.5px;font-weight:600;color:var(--text-secondary);margin-bottom:2px;">Layout</label>
            <select id="bcCustomLayout" onchange="window.BooksBarcode && window.BooksBarcode._setCustomField('layout', this.value)" style="padding:5px 6px;font-size:11.5px;">
              <option value="auto" ${(studioState.preset === "CUSTOM" ? studioState.custom.layout : spec.layout) === "auto" ? "selected" : ""}>Auto Fit</option>
              <option value="micro" ${spec.layout === "micro" ? "selected" : ""}>Micro Tag</option>
              <option value="compact" ${spec.layout === "compact" ? "selected" : ""}>Compact</option>
              <option value="standard" ${spec.layout === "standard" ? "selected" : ""}>Standard</option>
              <option value="shipping" ${spec.layout === "shipping" ? "selected" : ""}>Box / Shipping</option>
              <option value="butterfly" ${spec.layout === "butterfly" ? "selected" : ""}>Jewellery Butterfly</option>
            </select>
          </div>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;padding-top:6px;border-top:1px dashed var(--border-strong);">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <input type="text" id="bcSavePresetName" maxlength="32" placeholder="Name this size (e.g. 45×19mm Tag)" style="padding:4px 8px;font-size:11.5px;width:190px;" />
            <button type="button" id="bcSavePresetBtn" onclick="window.BooksBarcode && window.BooksBarcode._saveCustomPreset()" class="btn btn-xs btn-primary" style="white-space:nowrap;">Save Size Preset</button>
            ${isSaved ? `<button type="button" id="bcDeletePresetBtn" onclick="window.BooksBarcode && window.BooksBarcode._deleteSavedPreset()" class="btn btn-xs" style="color:var(--danger);white-space:nowrap;">Delete Saved</button>` : ""}
          </div>
          <div id="bcActiveSizeSummary" class="num" style="font-size:10.5px;color:var(--text-secondary);">${esc(buildActiveSummaryText(spec))}</div>
        </div>
      </div>
    `;
  }

  function renderStudioIntoSheet() {
    const hdr = document.getElementById("printDialogHeading");
    const box = document.getElementById("printSheetContent");
    if (!box) return;
    if (hdr) hdr.textContent = "Barcode Sticker Print Studio (Code 128B · All Sizes)";

    const spec = getActiveSpec();
    const itemRows = studioState.rows.map((r, idx) => `
      <tr>
        <td style="padding:4px 6px;font-weight:600;">${esc(r.item.name)}</td>
        <td style="padding:4px 6px;"><input type="text" value="${esc(r.code)}" data-bc-code="${idx}" oninput="window.BooksBarcode && window.BooksBarcode._setRowCode(${idx}, this.value)" class="num" style="padding:4px 6px;font-size:11.5px;width:140px;" /></td>
        <td style="padding:4px 6px;text-align:right;" class="num">₹${Number(r.item.selling_rate || 0).toFixed(2)}</td>
        <td style="padding:4px 6px;text-align:right;"><input type="number" min="0" max="200" value="${Number(r.copies || 0)}" data-bc-qty="${idx}" oninput="window.BooksBarcode && window.BooksBarcode._setRowQty(${idx}, this.value)" class="num text-right" style="padding:4px 6px;font-size:11.5px;width:72px;" /></td>
      </tr>
    `).join("");

    const totalLabels = studioState.rows.reduce((s, r) => s + Math.max(0, Math.floor(Number(r.copies || 0))), 0);

    box.innerHTML = `
      <div class="barcode-studio-layout" style="padding:14px 16px;">
        <div class="no-print" style="background:var(--bg-subtle);color:var(--text-primary);border:1px solid var(--border);border-radius:9px;padding:12px 14px;display:flex;flex-direction:column;gap:10px;">
          <div>
            <label style="display:block;font-size:11px;font-weight:700;color:var(--text-secondary);margin-bottom:4px;">Label Sheet / Thermal Roll / Tag Size</label>
            <div style="display:flex;gap:6px;align-items:center;">
              <select id="bcPresetSelect" onchange="window.BooksBarcode && window.BooksBarcode._setPreset(this.value)" class="select-sm" style="flex:1;min-width:0;">${buildPresetSelectOptionsHtml()}</select>
              <button type="button" id="bcToggleDimsBtn" onclick="window.BooksBarcode && window.BooksBarcode._toggleDimPanel()" class="btn btn-sm" style="white-space:nowrap;">${studioState.showDimPanel || studioState.preset === "CUSTOM" ? "Hide Size Editor" : "Custom Size"}</button>
            </div>
          </div>
          <div style="display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;font-size:12px;color:var(--text-primary);">
            <label style="display:flex;align-items:center;gap:4px;cursor:pointer;"><input type="checkbox" ${studioState.showCompany ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showCompany', this.checked)" style="width:auto;" /> Shop Name</label>
            <label style="display:flex;align-items:center;gap:4px;cursor:pointer;"><input type="checkbox" ${studioState.showPrice ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showPrice', this.checked)" style="width:auto;" /> MRP Price</label>
            <label style="display:flex;align-items:center;gap:4px;cursor:pointer;"><input type="checkbox" ${studioState.showHsnUnit ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showHsnUnit', this.checked)" style="width:auto;" /> HSN / Unit</label>
            <label style="display:flex;align-items:center;gap:4px;cursor:pointer;"><input type="checkbox" ${studioState.showCutBorder ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showCutBorder', this.checked)" style="width:auto;" /> Cut Guides</label>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._fillAllCopies(1)" class="btn btn-xs">1 Each</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._fillAllCopies(12)" class="btn btn-xs">12 Each</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._fillStockQty()" class="btn btn-xs">Match Stock Qty</button>
          </div>
          <div id="bcDimPanelContainer">${renderDimensionControlsHtml(spec)}</div>
          <details ${studioState.rows.length <= 6 ? "open" : ""} style="background:var(--bg-surface);color:var(--text-primary);border:1px solid var(--border);border-radius:7px;padding:8px 10px;">
            <summary style="cursor:pointer;font-size:12px;font-weight:700;color:var(--text-primary);">Stock Items &amp; Copies (<span id="bcTotalCountBadge">${totalLabels}</span> labels queued)</summary>
            <div style="max-height:210px;overflow-y:auto;margin-top:8px;">
              <table class="data-table" style="font-size:11.5px;">
                <thead><tr><th>Item</th><th>Barcode / SKU</th><th class="text-right">MRP</th><th class="text-right">Copies</th></tr></thead>
                <tbody>${itemRows}</tbody>
              </table>
            </div>
          </details>
        </div>
        <div id="barcodePreviewSheetWrap">
          ${buildLabelsHtml()}
        </div>
      </div>
    `;
  }

  function refreshPreviewOnly() {
    const spec = getActiveSpec();
    const wrap = document.getElementById("barcodePreviewSheetWrap");
    if (wrap) wrap.innerHTML = buildLabelsHtml();
    const cnt = document.getElementById("bcTotalCountBadge");
    if (cnt) cnt.textContent = String(studioState.rows.reduce((s, r) => s + Math.max(0, Math.floor(Number(r.copies || 0))), 0));
    const sum = document.getElementById("bcActiveSizeSummary");
    if (sum) sum.textContent = buildActiveSummaryText(spec);
  }

  function refreshControlsAndPreview() {
    const spec = getActiveSpec();
    const dimBox = document.getElementById("bcDimPanelContainer");
    if (dimBox) dimBox.innerHTML = renderDimensionControlsHtml(spec);
    const sel = document.getElementById("bcPresetSelect");
    if (sel) {
      sel.innerHTML = buildPresetSelectOptionsHtml();
      sel.value = studioState.preset;
    }
    const tog = document.getElementById("bcToggleDimsBtn");
    if (tog) tog.textContent = studioState.showDimPanel || studioState.preset === "CUSTOM" ? "Hide Size Editor" : "Custom Size (mm/in)";
    refreshPreviewOnly();
  }

  let lifecycleHooked = false;
  function ensurePrintStyleLifecycle(dlg, box) {
    if (lifecycleHooked) return;
    lifecycleHooked = true;
    dlg.addEventListener("close", clearPrintPageStyle);
    if (typeof MutationObserver !== "undefined") {
      const obs = new MutationObserver(() => {
        if (!box.querySelector("#barcodePreviewSheetWrap")) {
          clearPrintPageStyle();
        }
      });
      obs.observe(box, { childList: true });
    }
  }

  function openBarcodePrintModal(companyName, items, focusItemName = null, customCopiesMap = null) {
    const dlg = document.getElementById("printSheetDialog");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box) return;
    dlg.classList.add("studio-dialog");
    ensurePrintStyleLifecycle(dlg, box);
    document.getElementById("printToggleThermal58Btn")?.classList.add("hidden");
    document.getElementById("printToggleThermalBtn")?.classList.add("hidden");
    document.getElementById("printToggleA4Btn")?.classList.add("hidden");

    const list = Array.isArray(items) && items.length ? items : [];
    studioState.companyName = String(companyName || "Algorise BooksOS");
    studioState.rows = list.map((it, idx) => {
      let copies = 1;
      if (customCopiesMap) {
        copies = Object.hasOwn(customCopiesMap, it.name) ? customCopiesMap[it.name] : 0;
      } else if (focusItemName) {
        copies = it.name === focusItemName ? 12 : 0;
      } else {
        copies = idx === 0 ? 12 : 6;
      }
      return { item: it, code: deriveItemBarcodeCode(it, idx + 1), copies };
    });

    renderStudioIntoSheet();
    if (!dlg.open) dlg.showModal();
  }

  function ensureCustomMode() {
    if (studioState.preset !== "CUSTOM") {
      syncCustomFromPreset(studioState.preset);
      studioState.preset = "CUSTOM";
      studioState.showDimPanel = true;
      const sel = document.getElementById("bcPresetSelect");
      if (sel) sel.value = "CUSTOM";
    }
  }

  root.BooksBarcode = {
    PRESETS,
    encodeCode128B,
    renderBarcodeSvg,
    deriveItemBarcodeCode,
    generateAutoBarcode,
    openBarcodePrintModal,
    getActiveSpec,
    _setPreset(id) {
      studioState.preset = id;
      if (id !== "CUSTOM") syncCustomFromPreset(id);
      else {
        studioState.showDimPanel = true;
        studioState.custom.layout = "auto";
      }
      refreshControlsAndPreview();
    },
    _toggleDimPanel() {
      studioState.showDimPanel = !studioState.showDimPanel;
      refreshControlsAndPreview();
    },
    _setUnit(unit) {
      studioState.unit = unit === "in" ? "in" : "mm";
      refreshControlsAndPreview();
    },
    _setCustomDim(field, rawVal) {
      if (rawVal === "" || !Number.isFinite(Number(rawVal)) || Number(rawVal) <= 0) return;
      ensureCustomMode();
      const mmVal = studioState.unit === "in" ? Number(rawVal) * 25.4 : Number(rawVal);
      if (field === "labelW") studioState.custom.labelW = clampNum(mmVal, 12, 220, 50);
      if (field === "labelH") {
        studioState.custom.labelH = clampNum(mmVal, 8, 297, 25);
        if (studioState.custom.layout === "butterfly" && studioState.custom.labelH > 16) {
          studioState.custom.layout = "auto";
          const ls = document.getElementById("bcCustomLayout");
          if (ls) ls.value = "auto";
        }
        studioState.custom.barMm = round1(clampNum(studioState.custom.labelH * 0.34, 4.5, 24, 8));
        const bm = document.getElementById("bcCustomBarMm");
        if (bm) bm.value = String(studioState.custom.barMm);
      }
      refreshPreviewOnly();
    },
    _setCustomField(field, val) {
      ensureCustomMode();
      studioState.custom[field] = val;
      if (field === "paperMode") {
        studioState.custom.marginTop = val === "ROLL" ? 0 : 10;
        studioState.custom.marginSide = val === "ROLL" ? 0 : 5;
        refreshControlsAndPreview();
        return;
      }
      refreshPreviewOnly();
    },
    _applyQuickDim(wMm, hMm, cols, paperMode, layout = "auto") {
      studioState.preset = "CUSTOM";
      studioState.showDimPanel = true;
      studioState.custom = {
        paperMode: paperMode || "ROLL",
        cols: Number(cols || 1),
        labelW: round1(wMm),
        labelH: round1(hMm),
        gapX: Number(cols) > 1 ? 2 : 0,
        gapY: 2,
        marginTop: paperMode === "A4" ? 10 : 0,
        marginSide: paperMode === "A4" ? 5 : 0,
        barMm: round1(Math.max(4.5, Math.min(24, hMm * 0.34))),
        layout,
      };
      refreshControlsAndPreview();
    },
    _saveCustomPreset() {
      const inp = document.getElementById("bcSavePresetName");
      const rawName = (inp?.value || "").trim();
      const spec = getActiveSpec();
      const name = rawName || `Custom ${round1(spec.labelW)}×${round1(spec.labelH)}mm`;
      const id = "USER_" + Date.now().toString(36).toUpperCase();
      const list = loadSavedCustomPresets();
      list.unshift({ ...spec, id, group: "CUSTOM", label: name });
      persistSavedCustomPresets(list);
      studioState.preset = id;
      refreshControlsAndPreview();
    },
    _deleteSavedPreset() {
      const list = loadSavedCustomPresets().filter((p) => p.id !== studioState.preset);
      persistSavedCustomPresets(list);
      studioState.preset = "A4_24";
      syncCustomFromPreset("A4_24");
      refreshControlsAndPreview();
    },
    _setFlag(key, val) { studioState[key] = Boolean(val); refreshPreviewOnly(); },
    _setRowCode(idx, val) { if (studioState.rows[idx]) { studioState.rows[idx].code = sanitizeBarcodeText(val); refreshPreviewOnly(); } },
    _setRowQty(idx, val) { if (studioState.rows[idx]) { studioState.rows[idx].copies = Math.max(0, Number(val || 0)); refreshPreviewOnly(); } },
    _fillAllCopies(n) {
      studioState.rows.forEach((r, idx) => { r.copies = n; const inp = document.querySelector(`[data-bc-qty="${idx}"]`); if (inp) inp.value = String(n); });
      refreshPreviewOnly();
    },
    _fillStockQty() {
      studioState.rows.forEach((r, idx) => {
        const q = Math.max(1, Math.min(48, Math.round(Number(r.item.closing_qty ?? r.item.opening_qty ?? 1))));
        r.copies = q;
        const inp = document.querySelector(`[data-bc-qty="${idx}"]`);
        if (inp) inp.value = String(q);
      });
      refreshPreviewOnly();
    },
  };
})(typeof window !== "undefined" ? window : globalThis);
