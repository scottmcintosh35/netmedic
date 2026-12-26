// Every icon is drawn here, on a 24 x 24 grid, so that the page needs no icon font and no internet.
const PATHS = {
  // status: the shapes differ as well as the colors
  healthy: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M8 12.5l2.7 2.7L16 9.6"],
  attention: ["M12 3.8 2.8 19.7h18.4z", "M12 10v4.6", "M12 17.2v.1"],
  problem: ["M8.3 3h7.4L21 8.3v7.4L15.7 21H8.3L3 15.7V8.3z", "M9 9l6 6", "M15 9l-6 6"],
  incomplete: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M9.6 9.6a2.4 2.4 0 1 1 3.4 2.2c-.7.4-1 .8-1 1.6", "M12 16.4v.1"],
  running: ["M12 3a9 9 0 1 1-8.2 5.3"],
  stopped: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M9.3 9.3h5.4v5.4H9.3z"],
  unable: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M5.8 5.8l12.4 12.4"],
  untested: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M8 12h8"],
  waiting: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 7.5V12l3 2"],
  // problems and services
  "globe-off": ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M3 12h18", "M12 3c-5 5.4-5 12.6 0 18", "M12 3c5 5.4 5 12.6 0 18", "M3.5 3.5l17 17"],
  globe: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M3 12h18", "M12 3c-5 5.4-5 12.6 0 18", "M12 3c5 5.4 5 12.6 0 18"],
  gauge: ["M4.2 18.5a9 9 0 1 1 15.6 0z", "M12 13.5l3.8-4.6"],
  browser: ["M3 5h18v14H3z", "M3 9.2h18", "M6 7.1v.1", "M8.6 7.1v.1"],
  printer: ["M7 9V3.5h10V9", "M7 17H3.5V9h17v8H17", "M7 14h10v6.5H7z"],
  folder: ["M3 6h6.2l2 2.4H21V19H3z"],
  pulse: ["M2.5 12.5h4l3-7.5 4.6 14 2.9-6.5h4.5"],
  phone: ["M6.2 3.5h3l1.5 4.2-2 1.5a12 12 0 0 0 6 6l1.6-2 4.2 1.6v3a2 2 0 0 1-2.2 2A17 17 0 0 1 4.2 5.7a2 2 0 0 1 2-2.2z"],
  vpn: ["M12 3l7.5 2.8v5.4c0 4.6-3.2 8-7.5 9.8-4.3-1.8-7.5-5.2-7.5-9.8V5.8z", "M12 10.2v3.6", "M9.9 12h4.2"],
  app: ["M4 4h6.5v6.5H4z", "M13.5 4H20v6.5h-6.5z", "M4 13.5h6.5V20H4z", "M13.5 13.5H20V20h-6.5z"],
  heart: ["M12 20s-8-4.9-8-10.6A4.4 4.4 0 0 1 12 6.8a4.4 4.4 0 0 1 8 2.6C20 15.1 12 20 12 20z", "M7.5 12h2.2l1.4-2.6 1.8 4.6 1.3-2h2.3"],
  report: ["M6 3h8.5L19 7.5V21H6z", "M14 3v5h5", "M9 12.5h7", "M9 16h7"],
  mail: ["M3 5.5h18v13H3z", "M3.5 6.5l8.5 6.6 8.5-6.6"],
  calculator: ["M5 3h14v18H5z", "M8 6.5h8v3H8z", "M8.5 13v.1", "M12 13v.1", "M15.5 13v.1", "M8.5 17v.1", "M12 17v.1", "M15.5 17v.1"],
  server: ["M4 4h16v6.5H4z", "M4 13.5h16V20H4z", "M7.5 7.3v.1", "M7.5 16.8v.1"],
  cube: ["M12 3l8 4.4v9.2L12 21l-8-4.4V7.4z", "M4.2 7.5l7.8 4.4 7.8-4.4", "M12 12v9"],
  archive: ["M3.5 4h17v4.5h-17z", "M5 8.5V20h14V8.5", "M9.5 12.5h5"],
  chart: ["M4 20h16", "M7 16.5v-5", "M12 16.5v-10", "M17 16.5v-7"],
  // parts of the network
  host: ["M4 4h16v6.5H4z", "M4 13.5h16V20H4z", "M7.5 7.3v.1", "M7.5 16.8v.1"],
  local: ["M9 3.5h6V9H9z", "M3 15h6v5.5H3z", "M15 15h6v5.5h-6z", "M12 9v3", "M6 15v-3h12v3"],
  gateway: ["M3 13h18v6.5H3z", "M7 16.3v.1", "M10.5 16.3v.1", "M17 13V7.5", "M13.6 7.2a4.8 4.8 0 0 1 6.8 0", "M15.4 9.3a2.3 2.3 0 0 1 3.2 0"],
  internet: ["M7 18.5a4.4 4.4 0 0 1-.4-8.8 5.8 5.8 0 0 1 11.1 1.1 3.9 3.9 0 0 1-.5 7.7z"],
  dns: ["M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z", "M5 17a3 3 0 0 1 3-3h11", "M9 8h6"],
  destination: ["M12 21s-6.5-6.2-6.5-11.1a6.5 6.5 0 0 1 13 0C18.5 14.8 12 21 12 21z", "M12 7.6a2.4 2.4 0 1 0 0 4.8 2.4 2.4 0 0 0 0-4.8z"],
  // controls
  menu: ["M4 7h16", "M4 12h16", "M4 17h16"], close: ["M6 6l12 12", "M18 6L6 18"], home: ["M4 11l8-7 8 7", "M6.5 9.5V20h11V9.5"],
  history: ["M12 3a9 9 0 1 1-8.5 6", "M3 4v5h5", "M12 7.5V12l3.5 2"], help: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M9.6 9.6a2.4 2.4 0 1 1 3.4 2.2c-.7.4-1 .8-1 1.6", "M12 16.4v.1"],
  settings: ["M4 7h9", "M17 7h3", "M15 5a2 2 0 1 0 0 4 2 2 0 0 0 0-4z", "M4 12h3", "M11 12h9", "M9 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4z", "M4 17h9", "M17 17h3", "M15 15a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"],
  play: ["M8 5l11 7-11 7z"], stop: ["M6 6h12v12H6z"], copy: ["M9 9h11v11H9z", "M15 9V4H4v11h5"], download: ["M12 4v11", "M7.5 11l4.5 4.5 4.5-4.5", "M4.5 20h15"],
  print: ["M7 9V3.5h10V9", "M7 17H3.5V9h17v8H17", "M7 14h10v6.5H7z"], again: ["M20 12a8 8 0 1 1-2.5-5.8", "M20 3.5v4.7h-4.7"], details: ["M8 8l-4.5 4L8 16", "M16 8l4.5 4L16 16", "M13.5 5.5l-3 13"],
  arrow: ["M9 5.5l6.5 6.5L9 18.5"], back: ["M15 5.5L8.5 12l6.5 6.5"], info: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 11v5.5", "M12 7.7v.1"], plus: ["M12 5v14", "M5 12h14"],
  user: ["M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8z", "M4.5 20.5c.8-4 3.7-6 7.5-6s6.7 2 7.5 6"], tools: ["M14.5 6.5a4.5 4.5 0 0 0-6 5.8L3.5 17.3l3.2 3.2 5-5a4.5 4.5 0 0 0 5.8-6l-2.7 2.7-2.7-.3-.3-2.7z"],
  sun: ["M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z", "M12 2.5v2", "M12 19.5v2", "M2.5 12h2", "M19.5 12h2", "M5.3 5.3l1.4 1.4", "M17.3 17.3l1.4 1.4", "M18.7 5.3l-1.4 1.4", "M6.7 17.3l-1.4 1.4"], moon: ["M20 14.2A8.5 8.5 0 0 1 9.8 4 8.5 8.5 0 1 0 20 14.2z"],
  compare: ["M4 8h13", "M13.5 4.5L17 8l-3.5 3.5", "M20 16H7", "M10.5 12.5L7 16l3.5 3.5"], bell: ["M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15z", "M10 21h4"],
  star: ["M12 3.5l2.6 5.5 6 .8-4.4 4.2 1.1 6L12 17.1 6.7 20l1.1-6-4.4-4.2 6-.8z"],
};
const NS = "http://www.w3.org/2000/svg";
export const has = name => name in PATHS;
export function shape(name) {
  const g = document.createElementNS(NS, "g");
  for (const d of PATHS[name] || PATHS.app) { const p = document.createElementNS(NS, "path"); p.setAttribute("d", d); g.append(p); }
  return g;
}
/** An icon next to text is decoration; give it a label only when it stands alone. */
export function icon(name, size = 20, label = "") {
  const svg = document.createElementNS(NS, "svg");
  for (const [k, v] of Object.entries({viewBox: "0 0 24 24", width: size, height: size, class: "icon i-" + name, focusable: "false"})) svg.setAttribute(k, v);
  if (label) { svg.setAttribute("role", "img"); svg.setAttribute("aria-label", label); } else svg.setAttribute("aria-hidden", "true");
  svg.append(shape(name));
  return svg;
}
