/**
 * Algorise PeopleOS - High-Accuracy Front & Back Aadhaar Auto-OCR + QR Scanner
 * - Singleton Tesseract Worker + Adaptive Pixel Thresholding (glare/moiré tolerant)
 * - Dedicated Digit-Strip ROI (whitelist 0-9) for 12-digit UIDAI Aadhaar extraction
 * - Dedicated Right-Column ROI on Aadhaar Back for clean S/O & English Address extraction
 * - Verhoeff Checksum Validation + Optional QR Decode Fast-Path
 */

const AlgoriseAadhaarOCR = (function() {
  let tesseractPromise = null;
  let workerPromise = null;
  let jsQrPromise = null;

  const D_TABLE = [
    [0,1,2,3,4,5,6,7,8,9],[1,2,3,4,0,6,7,8,9,5],[2,3,4,0,1,7,8,9,5,6],[3,4,0,1,2,8,9,5,6,7],[4,0,1,2,3,9,5,6,7,8],
    [5,9,8,7,6,0,4,3,2,1],[6,5,9,8,7,1,0,4,3,2],[7,6,5,9,8,2,1,0,4,3],[8,7,6,5,9,3,2,1,0,4],[9,8,7,6,5,4,3,2,1,0]
  ];
  const P_TABLE = [
    [0,1,2,3,4,5,6,7,8,9],[1,5,7,6,2,8,3,0,9,4],[5,8,0,3,7,9,6,1,4,2],[8,9,1,6,0,4,3,5,2,7],
    [9,4,5,3,1,2,6,8,7,0],[4,2,8,6,5,7,3,9,0,1],[2,7,9,3,8,0,6,4,1,5],[7,0,4,6,9,1,3,2,5,8]
  ];

  function isValidVerhoeff(numStr) {
    const clean = String(numStr || '').replace(/\D+/g, '');
    if (!/^[2-9]\d{11}$/.test(clean)) return false;
    let c = 0;
    const rev = clean.split('').reverse().map(Number);
    for (let i = 0; i < rev.length; i++) c = D_TABLE[c][P_TABLE[i % 8][rev[i]]];
    return c === 0;
  }

  function loadScript(src, checkFn) {
    return new Promise(function(resolve, reject) {
      if (checkFn()) return resolve();
      const s = document.createElement('script');
      s.src = src;
      s.crossOrigin = 'anonymous';
      s.onload = () => checkFn() ? resolve() : reject(new Error('Loaded without global: ' + src));
      s.onerror = () => reject(new Error('Failed to load: ' + src));
      document.head.appendChild(s);
    });
  }

  function getWorker() {
    if (typeof window === 'undefined') return Promise.reject(new Error('Browser required'));
    if (workerPromise) return workerPromise;
    workerPromise = (async function() {
      if (!tesseractPromise) {
        tesseractPromise = loadScript('https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js', () => window.Tesseract);
      }
      await tesseractPromise;
      const w = await window.Tesseract.createWorker('eng');
      return w;
    })().catch(err => {
      workerPromise = null;
      throw err;
    });
    return workerPromise;
  }

  async function tryDecodeQrFromCanvas(canvas) {
    if (!canvas || typeof window === 'undefined') return '';
    try {
      if ('BarcodeDetector' in window) {
        const det = new window.BarcodeDetector({ formats: ['qr_code'] });
        const codes = await det.detect(canvas);
        if (codes && codes[0] && codes[0].rawValue) return codes[0].rawValue;
      }
    } catch(e) {}
    try {
      if (!jsQrPromise) {
        jsQrPromise = loadScript('https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.min.js', () => typeof window.jsQR === 'function');
      }
      await jsQrPromise;
      const ctx = canvas.getContext('2d');
      const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const qr = window.jsQR(imgData.data, imgData.width, imgData.height);
      if (qr && qr.data) return qr.data;
    } catch(e) {}
    return '';
  }

  function parseUidaiXmlQr(raw) {
    const s = String(raw || '');
    if (!s.includes('PrintLetterBarcodeData') && !s.includes('uid=')) return null;
    const attr = k => {
      const m = s.match(new RegExp(k + '=["\']([^"\']+)["\']', 'i'));
      return m ? m[1].trim() : '';
    };
    const uid = attr('uid').replace(/\D+/g, '');
    const name = attr('name').toUpperCase();
    const g = attr('gender');
    const gender = /^M/i.test(g) ? 'Male' : /^F/i.test(g) ? 'Female' : g;
    const dob = attr('dob') || attr('yob');
    const yrM = dob.match(/((?:19|20)\d{2})/);
    const age = yrM ? (new Date().getFullYear() - Number(yrM[1])) : null;
    const co = attr('co');
    const addrParts = [attr('house'), attr('street'), attr('loc'), attr('vtc'), attr('po'), attr('dist'), attr('state'), attr('pc')].filter(Boolean);
    return {
      aadhaarNumber: uid,
      verhoeffValid: isValidVerhoeff(uid),
      name,
      dob,
      age,
      gender,
      fatherName: co,
      address: addrParts.join(', ')
    };
  }

  function makeContrastCanvas(img, crop, targetWidth, mode) {
    const sx = Math.round((crop.x || 0) * img.width);
    const sy = Math.round((crop.y || 0) * img.height);
    const sw = Math.max(10, Math.round((crop.w || 1) * img.width));
    const sh = Math.max(10, Math.round((crop.h || 1) * img.height));
    const scale = targetWidth / sw;
    const cw = Math.round(sw * scale);
    const ch = Math.round(sh * scale);

    const can = document.createElement('canvas');
    can.width = cw;
    can.height = ch;
    const ctx = can.getContext('2d');
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, cw, ch);

    if (mode === 'raw') return can;

    // Pixel-level contrast stretch (and red-ink suppression for Aadhaar bottom line!)
    const imgData = ctx.getImageData(0, 0, cw, ch);
    const d = imgData.data;
    let sum = 0, minL = 255, maxL = 0;
    const lumArr = new Uint8Array(cw * ch);
    for (let i = 0, p = 0; i < d.length; i += 4, p++) {
      // Suppress red channel lines below digits: use max(R, G*0.6 + B*0.4) for strips so red line turns near-white while black digits stay dark!
      const l = mode === 'strip'
        ? Math.min(255, Math.round(d[i] * 0.72 + d[i + 1] * 0.20 + d[i + 2] * 0.08))
        : Math.round(0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]);
      lumArr[p] = l;
      sum += l;
      if (l < minL) minL = l;
      if (l > maxL) maxL = l;
    }
    const mean = sum / Math.max(1, lumArr.length);
    const span = Math.max(40, maxL - minL);
    const thresh = Math.max(40, mean * 0.72);

    for (let i = 0, p = 0; i < d.length; i += 4, p++) {
      const norm = Math.max(0, Math.min(255, Math.round(((lumArr[p] - minL) / span) * 255)));
      const val = mode === 'binarize' ? (lumArr[p] < thresh ? 0 : 255) : norm;
      d[i] = val; d[i + 1] = val; d[i + 2] = val; d[i + 3] = 255;
    }
    ctx.putImageData(imgData, 0, 0);
    return can;
  }

  function extractPhotoFromFront(img) {
    if (!img || typeof document === 'undefined') return '';
    try {
      const can = makeContrastCanvas(img, { x: 0.03, y: 0.20, w: 0.26, h: 0.56 }, 260, 'raw');
      return can.toDataURL('image/jpeg', 0.86);
    } catch (e) {
      return '';
    }
  }

  function decodeImageFile(file) {
    return new Promise(function(resolve, reject) {
      if (!file) return reject(new Error('No file'));
      const isImg = (file.type || '').startsWith('image/') || /\.(png|jpe?g|webp|bmp)$/i.test(file.name || '');
      const reader = new FileReader();
      reader.onload = function(ev) {
        const rawUrl = ev.target.result;
        if (!isImg) {
          resolve({ previewDataUrl: '', img: null, rawUrl });
          return;
        }
        const img = new Image();
        img.onload = function() {
          const pMax = 720;
          const pScale = Math.min(1, pMax / Math.max(img.width || 1, 1));
          const pCan = document.createElement('canvas');
          pCan.width = Math.round((img.width || 400) * pScale);
          pCan.height = Math.round((img.height || 260) * pScale);
          pCan.getContext('2d').drawImage(img, 0, 0, pCan.width, pCan.height);
          resolve({ previewDataUrl: pCan.toDataURL('image/jpeg', 0.78), img, rawUrl });
        };
        img.onerror = () => reject(new Error('Image decode failed'));
        img.src = rawUrl;
      };
      reader.onerror = () => reject(new Error('File read failed'));
      reader.readAsDataURL(file);
    });
  }

  function normalizeDigitCandidate(raw) {
    return String(raw || '')
      .replace(/[OoDQ]/g, '0')
      .replace(/[Il|!]/g, '1')
      .replace(/[Zz]/g, '2')
      .replace(/[Ss]/g, '5')
      .replace(/B/g, '8')
      .replace(/\D+/g, '');
  }

  function extractAadhaarNumber(text) {
    const cleanText = String(text || '');
    // Strictly horizontal separators only (never fuse across newlines!)
    const tripletRegex = /(?<!\d)([0-9OoIlBZS]{4}[ \t.\-_:,]{1,4}[0-9OoIlBZS]{4}[ \t.\-_:,]{1,4}[0-9OoIlBZS]{4})(?!\d)/g;
    const candidates = [];
    let m;
    while ((m = tripletRegex.exec(cleanText)) !== null) {
      const d = normalizeDigitCandidate(m[1]);
      if (/^[2-9]\d{11}$/.test(d) && !d.startsWith('1800')) candidates.push(d);
    }
    const solidRegex = /(?<!\d)([2-9]\d{11})(?!\d)/g;
    while ((m = solidRegex.exec(cleanText)) !== null) {
      if (!m[1].startsWith('1800')) candidates.push(m[1]);
    }
    const verhoeffMatch = candidates.find(d => isValidVerhoeff(d));
    if (verhoeffMatch) return verhoeffMatch;
    return candidates[0] || '';
  }

  function extractDobAndAge(text) {
    const str = String(text || '');
    const mDate = str.match(/(?:DOB|D\.O\.B\.|Birth|तिथि)[^0-9]{0,12}(\d{2}[\/\-]\d{2}[\/\-](?:19|20)\d{2})/i) ||
                  str.match(/\b(\d{2}[\/\-]\d{2}[\/\-](?:19|20)\d{2})\b/);
    if (mDate) {
      const dob = mDate[1].replace(/-/g, '/');
      const yr = Number(dob.slice(-4));
      const curYr = new Date().getFullYear();
      const age = (yr >= 1940 && yr <= curYr - 14) ? (curYr - yr) : 30;
      return { dob, age };
    }
    const mYob = str.match(/(?:Year\s*of\s*Birth|YOB)[^0-9]{0,8}((?:19|20)\d{2})/i);
    if (mYob) {
      const yr = Number(mYob[1]);
      const curYr = new Date().getFullYear();
      return { dob: mYob[1], age: (yr >= 1940 && yr <= curYr - 14) ? (curYr - yr) : 30 };
    }
    return { dob: '', age: null };
  }

  function extractGender(text) {
    const low = String(text || '').toLowerCase();
    if (/\bfemale\b|\bमहिला\b/.test(low)) return 'Female';
    if (/\bmale\b|\bपुरुष\b/.test(low)) return 'Male';
    return '';
  }

  function extractName(frontText) {
    const lines = String(frontText || '')
      .split(/\r?\n/)
      .map(l => l.replace(/[^A-Za-z .'-]/g, ' ').replace(/\s+/g, ' ').trim())
      .filter(l => l.length >= 3);

    const stopWords = /^(government|india|unique|identification|authority|aadhaar|aadhar|male|female|dob|birth|year|address|help|uidai|father|husband|enrollment|download|date|issue|print|bharat|sarkar|mer[ae]|pahchan)/i;
    const dobIdx = lines.findIndex(l => /dob|birth/i.test(l));
    const searchPool = dobIdx > 0 ? lines.slice(Math.max(0, dobIdx - 4), dobIdx).reverse() : lines;

    for (const line of searchPool) {
      if (stopWords.test(line)) continue;
      if (/\b(?:of|the|gov|uidai|govemment|goverment)\b/i.test(line)) continue;
      const words = line.split(' ').filter(w => w.length >= 2);
      if (words.length >= 1 && words.length <= 4 && words.every(w => /^[A-Za-z.]+$/.test(w))) {
        return line.toUpperCase();
      }
    }
    return '';
  }

  function extractFatherAndAddress(backText, frontText) {
    const src = String(backText || frontText || '')
      .replace(/S\/0/gi, 'S/O')
      .replace(/D\/0/gi, 'D/O')
      .replace(/W\/0/gi, 'W/O')
      .replace(/C\/0/gi, 'C/O');

    const fatherMatch = src.match(/\b([SDWC]\/O[:.\s]+[A-Za-z .'-]{3,42}?)(?:,|\n|$)/i);
    const fatherName = fatherMatch ? fatherMatch[1].replace(/\s+/g, ' ').trim() : '';

    const addrBlockMatch =
      src.match(/(?:Address\s*:?\s*)?([SDWC]\/O[\s\S]{10,240}?\b[1-9]\d{5}\b)/i) ||
      src.match(/(?:Address\s*:?)([\s\S]{15,240}?\b[1-9]\d{5}\b)/i) ||
      src.match(/(?:Address\s*:?\s*|S\/O\s*:?\s*)([\s\S]{15,180}?)(?=\n\s*\d{4}[\s\-]\d{4}|help@|$)/i);

    let address = '';
    if (addrBlockMatch) {
      const chosen = addrBlockMatch[1] || addrBlockMatch[0];
      address = chosen
        .replace(/^Address\s*:?\s*/i, '')
        .replace(/[^\x20-\x7E\n]/g, ' ')
        .replace(/[\r\n]+/g, ', ')
        .replace(/\s+/g, ' ')
        .replace(/,\s*,+/g, ',')
        .trim();
    }
    return { fatherName, address };
  }

  function splitIndianName(fullName, fatherName) {
    const clean = String(fullName || '').replace(/\s+/g, ' ').trim();
    const parts = clean ? clean.split(' ') : [];
    const fatherClean = String(fatherName || '')
      .replace(/^[SDWC]\/[O0][:.\s-]*/i, '')
      .replace(/\s+/g, ' ')
      .trim();
    const fatherFirst = fatherClean ? fatherClean.split(' ')[0] : '';

    if (parts.length >= 3) {
      return {
        firstName: parts[0],
        middleName: parts[1],
        lastName: parts.slice(2).join(' ')
      };
    }
    if (parts.length === 2) {
      return {
        firstName: parts[0],
        middleName: fatherFirst,
        lastName: parts[1]
      };
    }
    if (parts.length === 1) {
      return {
        firstName: parts[0],
        middleName: fatherFirst,
        lastName: ''
      };
    }
    return { firstName: '', middleName: fatherFirst, lastName: '' };
  }

  function parseAadhaarOcrText(frontText, backText, digitsHintText) {
    const combined = [frontText || '', backText || '', digitsHintText || ''].join('\n');
    const aadhaarNumber =
      extractAadhaarNumber(digitsHintText) ||
      extractAadhaarNumber(frontText) ||
      extractAadhaarNumber(backText) ||
      extractAadhaarNumber(combined);
    const { dob, age } = extractDobAndAge(combined);
    const gender = extractGender(combined);
    const name = extractName(frontText) || extractName(combined);
    const { fatherName, address } = extractFatherAndAddress(backText, frontText);
    const nameParts = splitIndianName(name, fatherName);

    return {
      aadhaarNumber,
      verhoeffValid: isValidVerhoeff(aadhaarNumber),
      name,
      firstName: nameParts.firstName,
      middleName: nameParts.middleName,
      lastName: nameParts.lastName,
      dob,
      age,
      gender,
      fatherName,
      address,
      rawFrontText: frontText || '',
      rawBackText: backText || ''
    };
  }

  async function scanFiles(opts) {
    const { frontFile, backFile, onProgress } = opts || {};
    const out = { frontPreview: '', backPreview: '', extractedPhotoDataUrl: '', frontText: '', backText: '', digitsText: '' };

    const [fDec, bDec] = await Promise.all([
      frontFile ? decodeImageFile(frontFile) : Promise.resolve(null),
      backFile ? decodeImageFile(backFile) : Promise.resolve(null)
    ]);

    if (fDec) out.frontPreview = fDec.previewDataUrl;
    if (bDec) out.backPreview = bDec.previewDataUrl;

    let qrParsed = null;
    if (fDec && fDec.img) {
      out.extractedPhotoDataUrl = extractPhotoFromFront(fDec.img);
      const fQr = makeContrastCanvas(fDec.img, { x: 0.68, y: 0.28, w: 0.30, h: 0.56 }, 600, 'contrast');
      const qrRaw = await tryDecodeQrFromCanvas(fQr);
      qrParsed = parseUidaiXmlQr(qrRaw);

      const fFull = makeContrastCanvas(fDec.img, { x: 0, y: 0, w: 1, h: 1 }, 960, 'contrast');
      if (onProgress) onProgress('Loading OCR Engine...');
      const worker = await getWorker();

      if (onProgress) onProgress('Scanning Aadhaar Front Side...');
      const rFront = await worker.recognize(fFull);
      out.frontText = (rFront && rFront.data && rFront.data.text) || '';

      // Dedicated single-line strip pass excluding QR code on right & fading out red underline
      if (!qrParsed || !qrParsed.aadhaarNumber) {
        if (onProgress) onProgress('Reading 12-Digit Aadhaar ID...');
        const fStrip = makeContrastCanvas(fDec.img, { x: 0.20, y: 0.65, w: 0.56, h: 0.19 }, 1100, 'strip');
        await worker.setParameters({ tessedit_char_whitelist: '0123456789 ', tessedit_pageseg_mode: '7' });
        const rStrip = await worker.recognize(fStrip);
        out.digitsText += '\n' + ((rStrip && rStrip.data && rStrip.data.text) || '');
        await worker.setParameters({ tessedit_char_whitelist: '', tessedit_pageseg_mode: '3' });
      }
    }

    if (bDec && bDec.img) {
      if (onProgress) onProgress('Scanning Aadhaar Back (Address & S/O)...');
      const worker = await getWorker();
      // Exact right column of Back card (x: 50%..98%, y: 14%..62%) avoids Hindi left column & bottom footer
      const bRight = makeContrastCanvas(bDec.img, { x: 0.50, y: 0.14, w: 0.48, h: 0.48 }, 1100, 'contrast');
      const rBackAddr = await worker.recognize(bRight);
      out.backText = (rBackAddr && rBackAddr.data && rBackAddr.data.text) || '';

      if (!qrParsed && !extractAadhaarNumber(out.digitsText + '\n' + out.frontText)) {
        const bStrip = makeContrastCanvas(bDec.img, { x: 0.22, y: 0.61, w: 0.62, h: 0.22 }, 1100, 'strip');
        await worker.setParameters({ tessedit_char_whitelist: '0123456789 ', tessedit_pageseg_mode: '7' });
        const rBStrip = await worker.recognize(bStrip);
        out.digitsText += '\n' + ((rBStrip && rBStrip.data && rBStrip.data.text) || '');
        await worker.setParameters({ tessedit_char_whitelist: '', tessedit_pageseg_mode: '3' });
      }
    }

    const ocrParsed = parseAadhaarOcrText(out.frontText, out.backText, out.digitsText);
    const mergedName = (qrParsed && qrParsed.name) || ocrParsed.name;
    const mergedFather = (qrParsed && qrParsed.fatherName) || ocrParsed.fatherName;
    const mergedParts = splitIndianName(mergedName, mergedFather);
    const merged = {
      aadhaarNumber: (qrParsed && qrParsed.aadhaarNumber) || ocrParsed.aadhaarNumber,
      verhoeffValid: (qrParsed && qrParsed.verhoeffValid) || ocrParsed.verhoeffValid,
      name: mergedName,
      firstName: mergedParts.firstName,
      middleName: mergedParts.middleName,
      lastName: mergedParts.lastName,
      dob: (qrParsed && qrParsed.dob) || ocrParsed.dob,
      age: (qrParsed && qrParsed.age) || ocrParsed.age,
      gender: (qrParsed && qrParsed.gender) || ocrParsed.gender,
      fatherName: mergedFather,
      address: (qrParsed && qrParsed.address) || ocrParsed.address,
      frontPreview: out.frontPreview,
      backPreview: out.backPreview,
      extractedPhotoDataUrl: out.extractedPhotoDataUrl
    };
    return merged;
  }

  return {
    isValidVerhoeff,
    splitIndianName,
    parseAadhaarOcrText,
    parseUidaiXmlQr,
    extractPhotoFromFront,
    scanFiles
  };
})();

if (typeof window !== 'undefined') {
  window.AlgoriseAadhaarOCR = AlgoriseAadhaarOCR;
}
