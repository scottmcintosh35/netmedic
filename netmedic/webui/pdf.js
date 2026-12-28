// A small PDF writer for the results of diagnostics: text only, made in the browser, so that nothing leaves this computer.

const REPLACE = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", "✔": "+", "✖": "x", "›": ">", "→": "->", "≥": ">=", "≤": "<=", "\t": "    "};
/** The fonts that every reader has know only the letters of Western Europe. Anything else becomes a question mark. */
const plain = text => [...String(text)].map(c => REPLACE[c] ?? (c >= " " && c <= "~" || c >= "\u00a0" && c <= "\u00ff" ? c : "?")).join("");
const quote = text => "(" + text.replace(/[\\()]/g, c => "\\" + c) + ")";
const COLOR = {ok: "0.07 0.45 0.22", warn: "0.52 0.31 0", bad: "0.70 0.13 0.13", head: "0.10 0.33 0.69", dim: "0.35 0.40 0.48", "": "0.06 0.11 0.20"};

function wrap(text, width) {
  const out = [], hang = " ".repeat(Math.min(width / 2, text.match(/^ */)[0].length + 2));
  let rest = text.trimEnd();
  while (rest.length > width) {
    let at = rest.lastIndexOf(" ", width);
    if (at <= hang.length) at = width;
    out.push(rest.slice(0, at));
    rest = hang + rest.slice(at).trimStart();
  }
  return [...out, rest];
}

/** title, facts: [[name, value]...], lines: [{text, level}...]. Returns the bytes of the file. */
export function pdf({title, facts = [], lines, letter = false}) {
  const [w, high] = letter ? [612, 792] : [595, 842], left = 42, size = 8.5, step = 11.5, columns = Math.floor((w - 2 * left) / (size * .6)), pages = [];
  let y = 0, page = null;
  const begin = () => { page = []; pages.push(page); y = high - 48; };
  const put = (text, {font = "F1", points = size, color = "", gap = step, x = left} = {}) => {
    if (y < 52) begin();
    page.push(`BT /${font} ${points} Tf ${COLOR[color] || COLOR[""]} rg ${x} ${y.toFixed(1)} Td ${quote(plain(text))} Tj ET`);
    y -= gap;
  };
  begin();
  for (const part of wrap(plain(title), 60)) put(part, {font: "F3", points: 16, gap: 21});
  for (const [name, value] of facts.filter(f => f[1])) for (const [i, part] of wrap(plain(value), 78).entries()) { if (!i) { put(name, {font: "F3", points: 9, color: "dim", gap: 0}); } put(part.trim(), {font: "F2", points: 9, gap: 13, x: left + 100}); }
  page.push(`0.8 0.83 0.88 RG 0.7 w ${left} ${(y + 3).toFixed(1)} m ${w - left} ${(y + 3).toFixed(1)} l S`); y -= 13;
  for (const {text, level = ""} of lines) for (const part of wrap(plain(text), columns)) put(part, {font: level === "head" ? "F4" : "F1", color: level});
  const objects = ["<< /Type /Catalog /Pages 2 0 R >>", `<< /Type /Pages /Count ${pages.length} /Kids [${pages.map((_, i) => `${7 + 2 * i} 0 R`).join(" ")}] >>`,
    ...["Courier", "Helvetica", "Helvetica-Bold", "Courier-Bold"].map(f => `<< /Type /Font /Subtype /Type1 /BaseFont /${f} /Encoding /WinAnsiEncoding >>`)];
  pages.forEach((p, i) => {
    const foot = `Page ${i + 1} of ${pages.length}`, body = [...p, `BT /F2 8 Tf ${COLOR.dim} rg ${left} 30 Td ${quote(plain(title).slice(0, 90))} Tj ET`, `BT /F2 8 Tf ${COLOR.dim} rg ${w - left - 52} 30 Td ${quote(foot)} Tj ET`].join("\n");
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${w} ${high}] /Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R /F4 6 0 R >> >> /Contents ${8 + 2 * i} 0 R >>`, `<< /Length ${body.length} >>\nstream\n${body}\nendstream`);
  });
  let file = "%PDF-1.4\n%\u00e2\u00e3\u00cf\u00d3\n";
  const at = objects.map((o, i) => { const here = file.length; file += `${i + 1} 0 obj\n${o}\nendobj\n`; return here; }), table = file.length;
  file += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${at.map(n => String(n).padStart(10, "0") + " 00000 n \n").join("")}trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${table}\n%%EOF\n`;
  return Uint8Array.from(file, c => c.charCodeAt(0));          // every letter is one byte by now
}
