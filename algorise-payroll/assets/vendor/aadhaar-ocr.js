/**
 * Algorise PeopleOS - Client-Side Aadhaar Card Front & Back Auto-OCR Scanner
 * Extracts Full 12-Digit Aadhaar (Employee ID), Name, DOB, Age, Gender, S/O & Address
 */

const AlgoriseAadhaarOCR = (function() {
  let tesseractPromise = null;

  // UIDAI Verhoeff Checksum Tables
  const D_TABLE = [
    [0,1,2,3,4,5,6,7,8,9],
    [1,2,3,4,0,6,7,8,9,5],
    [2,3,4,0,1,7,8,9,5,6],
    [3,4,0,1,2,8,9,5,6,7],
    [4,0,1,2,3,9,5,6,7,8],
    [5,9,8,7,6,0,4,3,2,1],
    [6,5,9,8,7,1,0,4,3,2],
    [7,6,5,9,8,2,1,0,4,3],
    [8,7,6,5,9,3,2,1,0,4],
    [9,8,7,6,5,4,3,2,1,0]
  ];
  const P_TABLE = [
    [0,1,2,3,4,5,6,7,8,9],
    [1,5,7,6,2,8,3,0,9,4],
    [5,8,0,3,7,9,6,1,4,2],
    [8,9,1,6,0,4,3,5,2,7],
    [9,4,5,3,1,2,6,8,7,0],
    [4,2,8,6,5,7,3,9,0,1],
    [2,7,9,3,8,0,6,4,1,5],
    [7,0,4,6,9,1,3,2,5,8]
  ];

  function isValidVerhoeff(numStr) {
    const clean = String(numStr || '').replace(/\D+/g, '');
    if (!/^[2-9]\d{11}$/.test(clean)) return false;
    let c = 0;
    const rev = clean.split('').reverse().map(Number);
    for (let i = 0; i < rev.length; i++) {
      c = D_TABLE[c][P_TABLE[i % 8][rev[i]]];
    }
    return c === 0;
  }

  function loadTesseract() {
    if (typeof window === 'undefined') return Promise.reject(new Error('Browser required for OCR'));
    if (window.Tesseract && typeof window.Tesseract.recognize === 'function') {
      return Promise.resolve(window.Tesseract);
    }
    if (tesseractPromise) return tesseractPromise;
    tesseractPromise = new Promise(function(resolve, reject) {
      const s = document.createElement('script');
      s.src = 'https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js';
      s.crossOrigin = 'anonymous';
      s.onload = () => window.Tesseract ? resolve(window.Tesseract) : reject(new Error('Tesseract loaded without global'));
      s.onerror = () => reject(new Error('Failed to load Tesseract OCR engine'));
      document.head.appendChild(s);
    });
    return tesseractPromise;
  }

  function preprocessFileForOcr(file) {
    return new Promise(function(resolve, reject) {
      if (!file) return reject(new Error('No file'));
      const isImg = (file.type || '').startsWith('image/') || /\.(png|jpe?g|webp|bmp)$/i.test(file.name || '');
      const reader = new FileReader();
      reader.onload = function(ev) {
        const rawUrl = ev.target.result;
        if (!isImg) {
          resolve({ previewDataUrl: '', ocrCanvas: null, rawUrl });
          return;
        }
        const img = new Image();
        img.onload = function() {
          // 1. Storage thumbnail (<= 720px)
          const pMax = 720;
          const pScale = Math.min(1, pMax / Math.max(img.width || 1, 1));
          const pCan = document.createElement('canvas');
          pCan.width = Math.round((img.width || 400) * pScale);
          pCan.height = Math.round((img.height || 260) * pScale);
          pCan.getContext('2d').drawImage(img, 0, 0, pCan.width, pCan.height);
          const previewDataUrl = pCan.toDataURL('image/jpeg', 0.78);

          // 2. High-contrast grayscale OCR canvas (~1400px wide for small phone photos)
          const targetW = Math.min(1600, Math.max(1000, img.width || 1000));
          const scale = targetW / Math.max(img.width || 1, 1);
          const oCan = document.createElement('canvas');
          oCan.width = Math.round((img.width || 1000) * scale);
          oCan.height = Math.round((img.height || 640) * scale);
          const ctx = oCan.getContext('2d');
          ctx.filter = 'grayscale(100%) contrast(145%) brightness(106%)';
          ctx.drawImage(img, 0, 0, oCan.width, oCan.height);

          resolve({ previewDataUrl, ocrCanvas: oCan, rawUrl });
        };
        img.onerror = () => reject(new Error('Image decode failed'));
        img.src = rawUrl;
      };
      reader.onerror = () => reject(new Error('File read failed'));
      reader.readAsDataURL(file);
    });
  }

  function extractAadhaarNumber(text) {
    const cleanText = String(text || '');
    // Match 4-4-4 triplets or 12 consecutive digits (allowing slight OCR spaces/hyphens)
    const regex = /(?<!\d)([2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4})(?!\d)/g;
    const candidates = [];
    let m;
    while ((m = regex.exec(cleanText)) !== null) {
      const d = m[1].replace(/\D+/g, '');
      if (d.length === 12 && !d.startsWith('1800')) candidates.push(d);
    }
    const verhoeffMatch = candidates.find(d => isValidVerhoeff(d));
    if (verhoeffMatch) return verhoeffMatch;
    // Secondary fallback for VID/noisy OCR (exclude 16-digit VID slices or phone numbers)
    const loose = cleanText.match(/\b(\d{4}\s+\d{4}\s+\d{4})\b/);
    if (loose) return loose[1].replace(/\D+/g, '');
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

    // Prefer clean 2-3 word Title/Upper name right above DOB line
    const searchPool = dobIdx > 0 ? lines.slice(Math.max(0, dobIdx - 4), dobIdx).reverse() : lines;
    for (const line of searchPool) {
      if (stopWords.test(line)) continue;
      if (/\b(?:of|the|gov|uidai|govemment)\b/i.test(line)) continue;
      const words = line.split(' ').filter(w => w.length >= 2);
      if (words.length >= 1 && words.length <= 4 && words.every(w => /^[A-Za-z.]+$/.test(w))) {
        return line.toUpperCase();
      }
    }
    return '';
  }

  function extractFatherAndAddress(backText, frontText) {
    const src = String(backText || frontText || '');
    const fatherMatch = src.match(/\b([SDWC]\/O[:.\s]+[A-Za-z .'-]{3,40}?)(?:,|\n|$)/i);
    const fatherName = fatherMatch ? fatherMatch[1].replace(/\s+/g, ' ').trim() : '';

    const addrBlockMatch = src.match(/(?:Address\s*:?|S\/O\s*:?|D\/O\s*:?|W\/O\s*:?|C\/O\s*:?)([\s\S]{10,240}?\b[1-9]\d{5}\b)/i);
    let address = '';
    if (addrBlockMatch) {
      address = addrBlockMatch[0]
        .replace(/^Address\s*:?\s*/i, '')
        .replace(/[^\x20-\x7E\n]/g, ' ')
        .replace(/[\r\n]+/g, ', ')
        .replace(/\s+/g, ' ')
        .replace(/,\s*,+/g, ',')
        .trim();
    }
    return { fatherName, address };
  }

  function parseAadhaarOcrText(frontText, backText) {
    const combined = (frontText || '') + '\n' + (backText || '');
    const aadhaarNumber = extractAadhaarNumber(frontText) || extractAadhaarNumber(backText) || extractAadhaarNumber(combined);
    const { dob, age } = extractDobAndAge(combined);
    const gender = extractGender(combined);
    const name = extractName(frontText) || extractName(combined);
    const { fatherName, address } = extractFatherAndAddress(backText, frontText);

    return {
      aadhaarNumber,
      verhoeffValid: isValidVerhoeff(aadhaarNumber),
      name,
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
    const result = {
      frontPreview: '',
      backPreview: '',
      frontText: '',
      backText: ''
    };

    const tasks = [];
    if (frontFile) {
      tasks.push(preprocessFileForOcr(frontFile).then(res => {
        result.frontPreview = res.previewDataUrl;
        result._frontCanvas = res.ocrCanvas;
      }));
    }
    if (backFile) {
      tasks.push(preprocessFileForOcr(backFile).then(res => {
        result.backPreview = res.previewDataUrl;
        result._backCanvas = res.ocrCanvas;
      }));
    }
    await Promise.all(tasks);

    // Run OCR if canvas images exist
    if (result._frontCanvas || result._backCanvas) {
      if (onProgress) onProgress('Loading OCR model...');
      const Tesseract = await loadTesseract();
      if (result._frontCanvas) {
        if (onProgress) onProgress('Scanning Aadhaar Front Side...');
        const rFront = await Tesseract.recognize(result._frontCanvas, 'eng');
        result.frontText = (rFront && rFront.data && rFront.data.text) || '';
      }
      if (result._backCanvas) {
        if (onProgress) onProgress('Scanning Aadhaar Back Side...');
        const rBack = await Tesseract.recognize(result._backCanvas, 'eng');
        result.backText = (rBack && rBack.data && rBack.data.text) || '';
      }
    }

    const parsed = parseAadhaarOcrText(result.frontText, result.backText);
    return Object.assign(parsed, {
      frontPreview: result.frontPreview,
      backPreview: result.backPreview
    });
  }

  return {
    isValidVerhoeff,
    parseAadhaarOcrText,
    preprocessFileForOcr,
    scanFiles
  };
})();

if (typeof window !== 'undefined') {
  window.AlgoriseAadhaarOCR = AlgoriseAadhaarOCR;
}
