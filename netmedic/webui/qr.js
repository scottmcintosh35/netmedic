// A QR code (ISO/IEC 18004) for the address that an authenticator app reads. It is drawn here, so that the secret never leaves this page.
// Bytes, error correction L, versions 1 to 20: up to 858 characters, which is more than such an address ever has.
import {s} from "/api.js";

const EC = [0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28], BLOCKS = [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8];
/** How many bytes a version holds, error correction included. */
const room = v => { const n = v > 1 ? Math.floor(v / 7) + 2 : 0; return Math.floor(((16 * v + 128) * v + 64 - (n ? (25 * n - 10) * n - 55 : 0) - (v > 6 ? 36 : 0)) / 8); };
const space = v => room(v) - EC[v] * BLOCKS[v];

// Reed-Solomon codes over GF(256) with the polynomial 0x11d
const EXP = [], LOG = [];
for (let i = 0, x = 1; i < 255; i++) { EXP[i] = x; LOG[x] = i; x = x << 1 ^ (x > 127 ? 0x11d : 0); }
const times = (a, b) => a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0;
function correction(data, n) {
  let g = [1];
  for (let i = 0; i < n; i++) { const next = Array(g.length + 1).fill(0); g.forEach((c, j) => { next[j] ^= c; next[j + 1] ^= times(c, EXP[i]); }); g = next; }
  const rest = [...data, ...Array(n).fill(0)];
  for (let i = 0; i < data.length; i++) if (rest[i]) { const f = rest[i]; g.forEach((c, j) => { rest[i + j] ^= times(c, f); }); }
  return rest.slice(data.length);
}

/** The code as rows of true (dark) and false. mask is only chosen by tests. */
export function qr(text, mask = null) {
  const bytes = [...new TextEncoder().encode(text)], v = EC.findIndex((_, i) => i && space(i) * 8 >= 4 + (i > 9 ? 16 : 8) + bytes.length * 8);
  if (v < 0) throw new Error("This text is too long for a QR code.");
  // the text as a row of bits, filled up to the size of the version
  const bits = [], put = (x, n) => { for (let i = n - 1; i >= 0; i--) bits.push(x >> i & 1); };
  put(4, 4); put(bytes.length, v > 9 ? 16 : 8); bytes.forEach(b => put(b, 8)); put(0, Math.min(4, space(v) * 8 - bits.length)); while (bits.length % 8) bits.push(0);
  const data = []; for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(""), 2));
  for (let i = 0; data.length < space(v); i++) data.push(i % 2 ? 0x11 : 0xec);
  // blocks with a correction each, then one byte of every block in turn
  const n = BLOCKS[v], short = Math.floor(data.length / n), longer = data.length % n, blocks = []; let at = 0;
  for (let i = 0; i < n; i++) { const size = short + (i >= n - longer ? 1 : 0); blocks.push(data.slice(at, at + size)); at += size; }
  const ends = blocks.map(b => correction(b, EC[v])), all = [];
  for (let i = 0; i <= short; i++) for (const b of blocks) if (i < b.length) all.push(b[i]);
  for (let i = 0; i < EC[v]; i++) for (const e of ends) all.push(e[i]);

  const size = 17 + 4 * v, grid = Array.from({length: size}, () => Array(size).fill(false)), fixed = grid.map(r => r.map(() => false));
  const set = (y, x, on) => { if (y >= 0 && x >= 0 && y < size && x < size) { grid[y][x] = !!on; fixed[y][x] = true; } };
  for (let i = 0; i < size; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
  for (const [cy, cx] of [[3, 3], [3, size - 4], [size - 4, 3]]) for (let y = -4; y < 5; y++) for (let x = -4; x < 5; x++) { const d = Math.max(Math.abs(y), Math.abs(x)); set(cy + y, cx + x, d !== 2 && d !== 4); }
  const count = v > 1 ? Math.floor(v / 7) + 2 : 0, step = count > 1 ? Math.ceil((size - 13) / (count * 2 - 2)) * 2 : 0, places = count ? [6, ...Array.from({length: count - 1}, (_, i) => size - 7 - (count - 2 - i) * step)] : [];
  places.forEach((cy, i) => places.forEach((cx, j) => { if (!(i === 0 && j === 0 || i === 0 && j === count - 1 || i === count - 1 && j === 0)) for (let y = -2; y < 3; y++) for (let x = -2; x < 3; x++) set(cy + y, cx + x, Math.max(Math.abs(y), Math.abs(x)) !== 1); }));
  const remainder = (value, by, len) => { let r = value; for (let i = 0; i < len; i++) r = r << 1 ^ (r >> len - 1) * by; return value << len | r; };
  if (v > 6) { const word = remainder(v, 0x1f25, 12); for (let i = 0; i < 18; i++) { const a = size - 11 + i % 3, b = Math.floor(i / 3); set(b, a, word >> i & 1); set(a, b, word >> i & 1); } }
  const format = m => {
    const word = remainder(1 << 3 | m, 0x537, 10) ^ 0x5412, bit = i => word >> i & 1;
    for (let i = 0; i < 6; i++) set(i, 8, bit(i));
    set(7, 8, bit(6)); set(8, 8, bit(7)); set(8, 7, bit(8));
    for (let i = 9; i < 15; i++) set(8, 14 - i, bit(i));
    for (let i = 0; i < 8; i++) set(8, size - 1 - i, bit(i));
    for (let i = 8; i < 15; i++) set(size - 15 + i, 8, bit(i));
    set(size - 8, 8, 1);
  };
  format(0);
  let k = 0;
  for (let right = size - 1; right > 0; right -= 2) {
    if (right === 6) right = 5;
    for (let i = 0; i < size; i++) for (const x of [right, right - 1]) { const y = (right + 1 & 2) === 0 ? size - 1 - i : i; if (!fixed[y][x]) { grid[y][x] = k < all.length * 8 && !!(all[k >> 3] >> 7 - (k & 7) & 1); k++; } }
  }
  const MASKS = [(y, x) => (y + x) % 2, y => y % 2, (y, x) => x % 3, (y, x) => (y + x) % 3, (y, x) => (Math.floor(y / 2) + Math.floor(x / 3)) % 2, (y, x) => y * x % 2 + y * x % 3, (y, x) => (y * x % 2 + y * x % 3) % 2, (y, x) => ((y + x) % 2 + y * x % 3) % 2];
  const turn = m => { for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (!fixed[y][x] && MASKS[m](y, x) === 0) grid[y][x] = !grid[y][x]; };
  /** How hard this is to read: long lines, blocks, what looks like a corner, and too much of one color. */
  const penalty = () => {
    let p = 0, dark = 0;
    for (const get of [(a, b) => grid[a][b], (a, b) => grid[b][a]]) for (let a = 0; a < size; a++) {
      let run = 0, line = "";
      for (let b = 0; b < size; b++) { const c = get(a, b); line += c ? 1 : 0; run = b && c === get(a, b - 1) ? run + 1 : 1; if (run === 5) p += 3; else if (run > 5) p++; }
      for (const pattern of ["10111010000", "00001011101"]) for (let i = line.indexOf(pattern); i >= 0; i = line.indexOf(pattern, i + 1)) p += 40;
    }
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) { if (grid[y][x]) dark++; if (y && x && grid[y][x] === grid[y - 1][x] && grid[y][x] === grid[y][x - 1] && grid[y][x] === grid[y - 1][x - 1]) p += 3; }
    return p + 10 * Math.floor(Math.abs(dark * 20 - size * size * 10) / (size * size));
  };
  if (mask === null) { let best = Infinity; for (let m = 0; m < 8; m++) { turn(m); format(m); const p = penalty(); if (p < best) { best = p; mask = m; } turn(m); } }
  turn(mask); format(mask);
  return grid;
}
/** The code as a picture, dark on white in every theme: many cameras cannot read the reverse. */
export function qrPicture(text, label) {
  const grid = qr(text), size = grid.length + 8, path = grid.flatMap((r, y) => r.map((on, x) => on ? `M${x + 4} ${y + 4}h1v1h-1z` : "")).join("");
  return s("svg", {viewBox: `0 0 ${size} ${size}`, class: "qr", role: "img", "aria-label": label, "shape-rendering": "crispEdges"}, s("rect", {width: size, height: size, fill: "#fff"}), s("path", {d: path, fill: "#000"}));
}
