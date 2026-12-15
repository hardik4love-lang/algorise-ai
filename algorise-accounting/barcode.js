/**
 * Algorise BooksOS — Pure Offline Code 128B Vector Barcode & Label Sheet Renderer
 * Generates scanner-accurate ISO/IEC 15417 Code 128B SVG barcodes with zero CDN
 * dependencies for A4 24-Up / 40-Up sticker sheets and 50x25mm thermal rolls.
 */
(function (root) {
  "use strict";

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

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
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
    // Standard EAN-13 check digit so common 13-digit scanners also accept it seamlessly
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
    const maxH = opts.heightPx ? `height:${Number(opts.heightPx)}px;` : `height:${barHeight}px;`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${totalModules} ${barHeight}" preserveAspectRatio="none" shape-rendering="crispEdges"${maxW} style="display:block;width:100%;${maxH}max-width:100%;background:#FFFFFF;" aria-label="Barcode ${esc(encoded.text)}">${rects.join("")}</svg>`;
  }

  const PRESETS = {
    A4_24: { id: "A4_24", label: "A4 Sticker Sheet (24 Labels · 3×8)", cols: 3, perPage: 24, barPx: 34, minH: "96px", thermal: false },
    A4_40: { id: "A4_40", label: "A4 Dense Tags (40 Labels · 4×10)", cols: 4, perPage: 40, barPx: 28, minH: "78px", thermal: false },
    TH_5025: { id: "TH_5025", label: "Thermal Roll (50 × 25 mm)", cols: 1, perPage: 1, barPx: 30, minH: "25mm", widthCss: "50mm", thermal: true },
    TH_2UP: { id: "TH_2UP", label: "Thermal 2-Up Roll (38 × 25 mm × 2)", cols: 2, perPage: 2, barPx: 26, minH: "25mm", widthCss: "80mm", thermal: true },
  };

  let studioState = {
    companyName: "Algorise BooksOS",
    preset: "A4_24",
    showCompany: true,
    showPrice: true,
    showHsnUnit: true,
    showCutBorder: true,
    rows: [],
  };

  function buildLabelsHtml() {
    const preset = PRESETS[studioState.preset] || PRESETS.A4_24;
    const labels = [];
    studioState.rows.forEach((row, idx) => {
      const qty = Math.max(0, Math.min(200, Math.floor(Number(row.copies || 0))));
      if (!qty) return;
      const code = sanitizeBarcodeText(row.code || deriveItemBarcodeCode(row.item, idx + 1));
      const it = row.item || {};
      const sell = Number(it.selling_rate || 0).toFixed(2);
      const unit = it.base_unit || "Pcs";
      const hsn = it.hsn_code || "";
      const svg = renderBarcodeSvg(code, { heightPx: preset.barPx });
      for (let c = 0; c < qty; c++) {
        labels.push(`
          <div class="bc-label-cell" style="background:#FFFFFF;color:#0F172A;border:${studioState.showCutBorder ? "1px dashed #94A3B8" : "1px solid transparent"};border-radius:3px;padding:${preset.id === "A4_40" || preset.thermal ? "4px 6px" : "7px 9px"};min-height:${preset.minH};display:flex;flex-direction:column;justify-content:space-between;break-inside:avoid;page-break-inside:avoid;overflow:hidden;">
            <div>
              ${studioState.showCompany ? `<div style="font-size:8px;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:#334155;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(studioState.companyName)}</div>` : ""}
              <div style="font-size:${preset.id === "A4_40" ? "9.5px" : "10.5px"};font-weight:800;line-height:1.2;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(it.name || row.code)}</div>
            </div>
            <div style="margin:3px 0 2px;">${svg}</div>
            <div style="display:flex;justify-content:space-between;align-items:baseline;gap:4px;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;font-size:${preset.id === "A4_40" ? "8px" : "9px"};">
              <span style="font-weight:700;letter-spacing:0.04em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(code)}</span>
              ${studioState.showPrice ? `<span style="font-weight:800;white-space:nowrap;">MRP ₹${sell}${studioState.showHsnUnit ? `/${esc(unit)}` : ""}</span>` : ""}
            </div>
            ${studioState.showHsnUnit && hsn ? `<div style="font-size:7.5px;color:#475569;margin-top:1px;">HSN: ${esc(hsn)} · GST ${esc(it.gst_rate ?? 5)}%</div>` : ""}
          </div>
        `);
      }
    });

    if (!labels.length) {
      return '<div style="padding:24px;text-align:center;color:#64748B;">Set copy count &gt; 0 on at least one stock item above to preview printable barcode stickers.</div>';
    }

    const wrapStyle = preset.widthCss
      ? `width:${preset.widthCss};margin:0 auto;display:grid;grid-template-columns:repeat(${preset.cols}, minmax(0, 1fr));gap:2mm;background:#FFFFFF;`
      : `display:grid;grid-template-columns:repeat(${preset.cols}, minmax(0, 1fr));gap:8px;background:#FFFFFF;`;
    return `<div class="barcode-sheet-grid ${preset.thermal ? "is-thermal-roll" : "is-a4-sheet"}" style="${wrapStyle}">${labels.join("")}</div>`;
  }

  function renderStudioIntoSheet() {
    const hdr = document.getElementById("printDialogHeading");
    const box = document.getElementById("printSheetContent");
    if (!box) return;
    if (hdr) hdr.textContent = "Barcode Sticker Print Studio (Code 128B)";

    const presetOpts = Object.values(PRESETS).map((p) =>
      `<option value="${esc(p.id)}" ${studioState.preset === p.id ? "selected" : ""}>${esc(p.label)}</option>`
    ).join("");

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
      <div class="no-print" style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:9px;padding:12px 14px;margin-bottom:14px;display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:end;justify-content:space-between;">
          <div style="min-width:220px;flex:1;">
            <label style="display:block;font-size:11px;font-weight:700;color:#475569;margin-bottom:3px;">Label Sheet / Thermal Printer Preset</label>
            <select id="bcPresetSelect" onchange="window.BooksBarcode && window.BooksBarcode._setPreset(this.value)" style="padding:6px 8px;font-size:12px;">${presetOpts}</select>
          </div>
          <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;font-size:12px;">
            <label style="display:flex;align-items:center;gap:4px;"><input type="checkbox" ${studioState.showCompany ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showCompany', this.checked)" style="width:auto;" /> Shop Name</label>
            <label style="display:flex;align-items:center;gap:4px;"><input type="checkbox" ${studioState.showPrice ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showPrice', this.checked)" style="width:auto;" /> MRP Price</label>
            <label style="display:flex;align-items:center;gap:4px;"><input type="checkbox" ${studioState.showHsnUnit ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showHsnUnit', this.checked)" style="width:auto;" /> HSN / Unit</label>
            <label style="display:flex;align-items:center;gap:4px;"><input type="checkbox" ${studioState.showCutBorder ? "checked" : ""} onchange="window.BooksBarcode && window.BooksBarcode._setFlag('showCutBorder', this.checked)" style="width:auto;" /> Cut Guides</label>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._fillAllCopies(1)" class="btn btn-xs">1 Each</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._fillAllCopies(12)" class="btn btn-xs">12 Each</button>
            <button type="button" onclick="window.BooksBarcode && window.BooksBarcode._fillStockQty()" class="btn btn-xs">Match Stock Qty</button>
          </div>
        </div>
        <details ${studioState.rows.length <= 6 ? "open" : ""} style="background:#FFFFFF;border:1px solid #CBD5E1;border-radius:7px;padding:6px 10px;">
          <summary style="cursor:pointer;font-size:12px;font-weight:700;color:#0F172A;">Select Stock Items &amp; Label Copies (<span id="bcTotalCountBadge">${totalLabels}</span> labels queued)</summary>
          <div style="max-height:175px;overflow-y:auto;margin-top:6px;">
            <table style="width:100%;border-collapse:collapse;font-size:12px;">
              <thead><tr style="border-bottom:1px solid #CBD5E1;color:#475569;font-size:10.5px;text-transform:uppercase;"><th style="text-align:left;padding:4px 6px;">Item</th><th style="text-align:left;padding:4px 6px;">Barcode / SKU</th><th style="text-align:right;padding:4px 6px;">MRP</th><th style="text-align:right;padding:4px 6px;">Copies</th></tr></thead>
              <tbody>${itemRows}</tbody>
            </table>
          </div>
        </details>
      </div>
      <div id="barcodePreviewSheetWrap" style="background:#FFFFFF;padding:10px;border:1px solid #E2E8F0;border-radius:8px;">
        ${buildLabelsHtml()}
      </div>
    `;
  }

  function refreshPreviewOnly() {
    const wrap = document.getElementById("barcodePreviewSheetWrap");
    if (wrap) wrap.innerHTML = buildLabelsHtml();
    const cnt = document.getElementById("bcTotalCountBadge");
    if (cnt) cnt.textContent = String(studioState.rows.reduce((s, r) => s + Math.max(0, Math.floor(Number(r.copies || 0))), 0));
  }

  function openBarcodePrintModal(companyName, items, focusItemName = null, customCopiesMap = null) {
    const dlg = document.getElementById("printSheetDialog");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box) return;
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

  root.BooksBarcode = {
    encodeCode128B,
    renderBarcodeSvg,
    deriveItemBarcodeCode,
    generateAutoBarcode,
    openBarcodePrintModal,
    _setPreset(id) { studioState.preset = id; refreshPreviewOnly(); },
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
