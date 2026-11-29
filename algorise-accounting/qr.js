/**
 * Algorise BooksQR — Compact Zero-Dependency ISO 18004 QR Generator (ECC Level L, Versions 1–10)
 * Draws real scannable UPI Payment & e-Invoice QR codes onto <canvas> with zero external CDNs.
 */
(function (root) {
  "use strict";

  // Version 1..10 (1-indexed), ECC-L: [totalDataCodewords, numBlocks, ecPerBlock, alignmentCenters]
  const V_SPEC = [
    null,
    [19, 1, 7, []],
    [34, 1, 10, [6, 18]],
    [55, 1, 15, [6, 22]],
    [80, 1, 20, [6, 26]],
    [108, 1, 26, [6, 30]],
    [136, 2, 18, [6, 34]],
    [156, 2, 20, [6, 22, 38]],
    [194, 2, 24, [6, 24, 42]],
    [232, 2, 30, [6, 26, 46]],
    [274, 4, 18, [6, 28, 50]],
  ];

  // GF(256) with primitive poly 0x11D
  const GF_EXP = new Uint8Array(512);
  const GF_LOG = new Uint8Array(256);
  (function initGF() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      GF_EXP[i] = x;
      GF_LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
  })();

  function gfMul(a, b) {
    if (a === 0 || b === 0) return 0;
    return GF_EXP[GF_LOG[a] + GF_LOG[b]];
  }

  function rsGeneratorPoly(degree) {
    let poly = [1];
    for (let i = 0; i < degree; i++) {
      const next = new Array(poly.length + 1).fill(0);
      const factor = GF_EXP[i];
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], factor);
      }
      poly = next;
    }
    return poly;
  }

  function rsComputeRemainder(data, ecLen) {
    const gen = rsGeneratorPoly(ecLen);
    const res = new Array(data.length + ecLen).fill(0);
    for (let i = 0; i < data.length; i++) res[i] = data[i];
    for (let i = 0; i < data.length; i++) {
      const coef = res[i];
      if (coef !== 0) {
        for (let j = 0; j < gen.length; j++) {
          res[i + j] ^= gfMul(gen[j], coef);
        }
      }
    }
    return res.slice(data.length);
  }

  function pickVersion(byteLen) {
    for (let v = 1; v < V_SPEC.length; v++) {
      const cap = V_SPEC[v][0];
      const headerBytes = v <= 9 ? 2 : 3; // mode(4) + count(8 or 16) rounded conservatively
      if (byteLen + headerBytes <= cap) return v;
    }
    throw new Error("QR payload too long for Versions 1-10");
  }

  function encodeDataCodewords(bytes, version) {
    const totalData = V_SPEC[version][0];
    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
    };
    pushBits(0b0100, 4); // Byte mode
    pushBits(bytes.length, version <= 9 ? 8 : 16);
    for (let i = 0; i < bytes.length; i++) pushBits(bytes[i], 8);

    const maxBits = totalData * 8;
    const rem = Math.min(4, maxBits - bits.length);
    for (let i = 0; i < rem; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);

    const padBytes = [0xec, 0x11];
    let p = 0;
    while (bits.length < maxBits) {
      pushBits(padBytes[p % 2], 8);
      p++;
    }
    const codewords = [];
    for (let i = 0; i < bits.length; i += 8) {
      let b = 0;
      for (let j = 0; j < 8; j++) b = (b << 1) | bits[i + j];
      codewords.push(b);
    }
    return codewords;
  }

  function interleaveBlocks(dataCodewords, version) {
    const [, numBlocks, ecPerBlock] = V_SPEC[version];
    const shortLen = Math.floor(dataCodewords.length / numBlocks);
    const longBlocks = dataCodewords.length % numBlocks;
    const dataBlocks = [];
    const ecBlocks = [];
    let offset = 0;
    for (let b = 0; b < numBlocks; b++) {
      const len = shortLen + (b >= numBlocks - longBlocks ? 1 : 0);
      const block = dataCodewords.slice(offset, offset + len);
      offset += len;
      dataBlocks.push(block);
      ecBlocks.push(rsComputeRemainder(block, ecPerBlock));
    }
    const finalBits = [];
    const pushByte = (byte) => {
      for (let bit = 7; bit >= 0; bit--) finalBits.push((byte >>> bit) & 1);
    };
    const maxBlockLen = shortLen + (longBlocks > 0 ? 1 : 0);
    for (let i = 0; i < maxBlockLen; i++) {
      for (let b = 0; b < numBlocks; b++) {
        if (i < dataBlocks[b].length) pushByte(dataBlocks[b][i]);
      }
    }
    for (let i = 0; i < ecPerBlock; i++) {
      for (let b = 0; b < numBlocks; b++) pushByte(ecBlocks[b][i]);
    }
    return finalBits;
  }

  function buildFunctionGrid(version) {
    const size = version * 4 + 17;
    const grid = Array.from({ length: size }, () => new Int8Array(size).fill(-1));
    const fixed = Array.from({ length: size }, () => new Uint8Array(size));

    const setMod = (r, c, dark) => {
      if (r >= 0 && r < size && c >= 0 && c < size) {
        grid[r][c] = dark ? 1 : 0;
        fixed[r][c] = 1;
      }
    };

    const drawFinder = (r0, c0) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const inSquare = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const border = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          const inner = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          setMod(r0 + dr, c0 + dc, inSquare && (border || inner));
        }
      }
    };
    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns
    const centers = V_SPEC[version][3];
    for (const r of centers) {
      for (const c of centers) {
        if (fixed[r][c]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const dark = Math.abs(dr) === 2 || Math.abs(dc) === 2 || (dr === 0 && dc === 0);
            setMod(r + dr, c + dc, dark);
          }
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      const dark = i % 2 === 0;
      if (!fixed[6][i]) setMod(6, i, dark);
      if (!fixed[i][6]) setMod(i, 6, dark);
    }

    // Dark module + reserve format areas
    setMod(size - 8, 8, true);
    for (let i = 0; i < 9; i++) {
      if (!fixed[8][i]) { fixed[8][i] = 1; grid[8][i] = 0; }
      if (!fixed[i][8]) { fixed[i][8] = 1; grid[i][8] = 0; }
    }
    for (let i = 0; i < 8; i++) {
      fixed[8][size - 1 - i] = 1; grid[8][size - 1 - i] = 0;
      fixed[size - 1 - i][8] = 1; grid[size - 1 - i][8] = 0;
    }

    // Version info for v >= 7 (BCH 18,6)
    if (version >= 7) {
      let rem = version;
      for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      const vBits = (version << 12) | rem;
      for (let i = 0; i < 18; i++) {
        const bit = (vBits >>> i) & 1;
        const a = Math.floor(i / 3);
        const b = size - 11 + (i % 3);
        setMod(a, b, Boolean(bit));
        setMod(b, a, Boolean(bit));
      }
    }

    return { size, grid, fixed };
  }

  function applyFormatInfo(grid, mask) {
    const size = grid.length;
    // ECC Level L (01) + 3-bit mask => BCH(15,5) masked with 0x5412
    const data = (0b01 << 3) | mask;
    let rem = data;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    const fmt = ((data << 10) | rem) ^ 0x5412;

    for (let i = 0; i < 6; i++) {
      const bit = (fmt >>> i) & 1;
      grid[8][i] = bit;
      grid[size - 1 - i][8] = bit;
    }
    grid[8][7] = (fmt >>> 6) & 1;
    grid[size - 7][8] = (fmt >>> 6) & 1;
    grid[8][8] = (fmt >>> 7) & 1;
    grid[8][size - 8] = (fmt >>> 7) & 1;
    grid[7][8] = (fmt >>> 8) & 1;
    grid[8][size - 7] = (fmt >>> 8) & 1;
    for (let i = 9; i < 15; i++) {
      const bit = (fmt >>> i) & 1;
      grid[14 - i][8] = bit;
      grid[8][size - 15 + i] = bit;
    }
  }

  function maskBit(mask, r, c) {
    switch (mask) {
      case 0: return (r + c) % 2 === 0;
      case 1: return r % 2 === 0;
      case 2: return c % 3 === 0;
      case 3: return (r + c) % 3 === 0;
      case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
      case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
      case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
      default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
    }
  }

  function penaltyScore(grid) {
    const n = grid.length;
    let penalty = 0;
    for (let r = 0; r < n; r++) {
      let run = 1;
      for (let c = 1; c < n; c++) {
        if (grid[r][c] === grid[r][c - 1]) run++;
        else { if (run >= 5) penalty += 3 + (run - 5); run = 1; }
      }
      if (run >= 5) penalty += 3 + (run - 5);
    }
    for (let c = 0; c < n; c++) {
      let run = 1;
      for (let r = 1; r < n; r++) {
        if (grid[r][c] === grid[r - 1][c]) run++;
        else { if (run >= 5) penalty += 3 + (run - 5); run = 1; }
      }
      if (run >= 5) penalty += 3 + (run - 5);
    }
    return penalty;
  }

  function encodeMatrix(text) {
    const bytes = typeof TextEncoder !== "undefined"
      ? new TextEncoder().encode(String(text || ""))
      : Uint8Array.from(Buffer.from(String(text || ""), "utf8"));
    const version = pickVersion(bytes.length);
    const bits = interleaveBlocks(encodeDataCodewords(bytes, version), version);
    const { size, grid: baseGrid, fixed } = buildFunctionGrid(version);

    let bestGrid = null;
    let bestScore = Infinity;

    for (let mask = 0; mask < 8; mask++) {
      const g = baseGrid.map((row) => new Int8Array(row));
      let idx = 0;
      let up = true;
      for (let right = size - 1; right >= 1; right -= 2) {
        if (right === 6) right = 5;
        for (let vert = 0; vert < size; vert++) {
          const r = up ? size - 1 - vert : vert;
          for (let j = 0; j < 2; j++) {
            const c = right - j;
            if (!fixed[r][c]) {
              const bit = idx < bits.length ? bits[idx++] : 0;
              g[r][c] = bit ^ (maskBit(mask, r, c) ? 1 : 0);
            }
          }
        }
        up = !up;
      }
      applyFormatInfo(g, mask);
      const score = penaltyScore(g);
      if (score < bestScore) {
        bestScore = score;
        bestGrid = g;
      }
    }
    return bestGrid;
  }

  function drawToCanvas(canvas, text, pxSize = 180) {
    if (!canvas) return false;
    const matrix = encodeMatrix(text);
    const count = matrix.length;
    const quiet = 2;
    const total = count + quiet * 2;
    const scale = Math.max(2, Math.floor(pxSize / total));
    const dim = total * scale;
    canvas.width = dim;
    canvas.height = dim;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#FFFFFF";
    ctx.fillRect(0, 0, dim, dim);
    ctx.fillStyle = "#0F172A";
    for (let r = 0; r < count; r++) {
      for (let c = 0; c < count; c++) {
        if (matrix[r][c]) {
          ctx.fillRect((c + quiet) * scale, (r + quiet) * scale, scale, scale);
        }
      }
    }
    return true;
  }

  const api = { encodeMatrix, drawToCanvas };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.BooksQR = api;
})(typeof window !== "undefined" ? window : globalThis);
