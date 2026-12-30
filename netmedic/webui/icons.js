// Every icon is drawn here, on a 24 x 24 grid, so that the page needs no icon font and no internet.
const PATHS = {
  shield: ["M12 2 21 6v5q0 7-9 11Q3 18 3 11V6z", "m8 12 3 3 5-6"],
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
  bolt: ["M13 2.5L5 13.5h6l-1 8 8.5-11.5h-6z"], shuffle: ["M3 7h4l10 10h4", "M3 17h4l3-3", "M14 10l3-3h4", "M18.5 4.5L21 7l-2.5 2.5", "M18.5 14.5L21 17l-2.5 2.5"], pulse: ["M2.5 12.5h4l3-7.5 4.6 14 2.9-6.5h4.5"],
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
  search: ["M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13z", "M15.4 15.4L20.5 20.5"], sidebar: ["M4 5h16v14H4z", "M9.5 5v14", "M15.5 9.5L13 12l2.5 2.5"], leave: ["M13 4H5v16h8", "M10.5 12H20", "M16.5 8.5L20 12l-3.5 3.5"],
  board: ["M4 4h7v9H4z", "M13.5 4H20v5.5h-6.5z", "M4 15.5h7V20H4z", "M13.5 12H20v8h-6.5z"], map: ["M9.5 3.5h5V8h-5z", "M3 16h5v4.5H3z", "M16 16h5v4.5h-5z", "M12 8v4", "M5.5 16v-4h13v4"], screen: ["M3 4.5h18v12H3z", "M8.5 20h7", "M12 16.5V20"],
  status: ["M4 5h16", "M4 12h16", "M4 19h16", "M8 3.4a1.6 1.6 0 1 0 0 3.2 1.6 1.6 0 0 0 0-3.2z", "M15 10.4a1.6 1.6 0 1 0 0 3.2 1.6 1.6 0 0 0 0-3.2z", "M10 17.4a1.6 1.6 0 1 0 0 3.2 1.6 1.6 0 0 0 0-3.2z"],
  lock: ["M5.5 11h13v9.5h-13z", "M8.5 11V8a3.5 3.5 0 0 1 7 0v3"], unlock: ["M5.5 11h13v9.5h-13z", "M8.5 11V8a3.5 3.5 0 0 1 6.8-1.1"], grip: ["M9 6v.1", "M15 6v.1", "M9 12v.1", "M15 12v.1", "M9 18v.1", "M15 18v.1"], more: ["M5 12v.1", "M12 12v.1", "M19 12v.1"],
  full: ["M4 9V4h5", "M20 9V4h-5", "M4 15v5h5", "M20 15v5h-5"], thermometer: ["M10 4a2 2 0 0 1 4 0v9.2a4.2 4.2 0 1 1-4 0z", "M12 9v7"], battery: ["M3 7.5h15.5v9H3z", "M21 10.5v3", "M6 10.5v3", "M9.2 10.5v3"], wifi: ["M3.5 9.5a12.5 12.5 0 0 1 17 0", "M6.7 13a7.8 7.8 0 0 1 10.6 0", "M9.8 16.4a3.3 3.3 0 0 1 4.4 0", "M12 19.6v.1"],
  switch: ["M2.5 8h19v8h-19z", "M6 11v2", "M9 11v2", "M12 11v2", "M15 11v2", "M18.5 12v.1"], firewall: ["M4 4.5h16v15H4z", "M4 9.5h16", "M4 14.5h16", "M10 4.5v5", "M15 9.5v5", "M9 14.5v5"], camera: ["M3.5 7.5h11v9h-11z", "M14.5 11l6-3v8l-6-3"], laptop: ["M5 5h14v10H5z", "M2.5 19h19"],
  volume: ["M4 9.5h3.5L12 5.5v13l-4.5-4H4z", "M15 9.2a4 4 0 0 1 0 5.6", "M17.5 6.5a8 8 0 0 1 0 11"], mute: ["M4 9.5h3.5L12 5.5v13l-4.5-4H4z", "M15.5 9.5l5 5", "M20.5 9.5l-5 5"], minus: ["M5 12h14"], up: ["M5.5 15L12 8.5l6.5 6.5"], down: ["M5.5 9l6.5 6.5L18.5 9"],
  upload: ["M12 15.5v-11", "M7.5 9L12 4.5 16.5 9", "M4.5 20h15"], maintenance: ["M14.5 6.5a4.5 4.5 0 0 0-6 5.8L3.5 17.3l3.2 3.2 5-5a4.5 4.5 0 0 0 5.8-6l-2.7 2.7-2.7-.3-.3-2.7z"], information: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 11v5.5", "M12 7.7v.1"], trash: ["M5 7h14", "M9.5 7V4.5h5V7", "M7 7l1 13h8l1-13", "M10.5 10.5v6", "M13.5 10.5v6"], pencil: ["M4 20l1-4.5L16 4.5l3.5 3.5L8.5 19z"],
  calendar: ["M4 5.500h16V20H4z", "M4 10h16", "M8.500 3v4", "M15.500 3v4", "M8 14v.1", "M12 14v.1", "M16 14v.1"], router: ["M3.500 13h17v6.500h-17z", "M7 16.300v.1", "M10 16.300v.1", "M17 13V8.500", "M13.800 7a4.500 4.500 0 0 1 6.400 0", "M12 4.800a7.500 7.500 0 0 1 10 0"], link: ["M9.500 14.500l5-5", "M11 6.500l1.500-1.500a4 4 0 0 1 5.700 5.700L16.500 12.300", "M13 17.500L11.500 19a4 4 0 0 1-5.700-5.700L7.500 11.700"], table: ["M3.500 5h17v14.500h-17z", "M3.500 10h17", "M3.500 14.700h17", "M9.500 5v14.500"],
  snooze: ["M12 5a8 8 0 1 0 0 16 8 8 0 0 0 0-16z", "M9.8 10h4.4l-4.4 5.5h4.4", "M4 6.5L7 4", "M20 6.5L17 4"], people: ["M9 5a3.3 3.3 0 1 0 0 6.6A3.3 3.3 0 0 0 9 5z", "M3 19.5c.6-3.4 2.9-5 6-5s5.400 1.600 6 5", "M15.500 5.300a3.200 3.200 0 0 1 0 6", "M17.500 14.800c2 .6 3.200 2.200 3.500 4.700"], headset: ["M4.500 14v-2a7.500 7.500 0 0 1 15 0v2", "M4.500 13.500H8v5.500H4.500z", "M16 13.500h3.500v5.500H16z", "M18 19c0 1.500-1.500 2.300-4 2.300"],
  clipboard: ["M8 5H5.500v15.500h13V5H16", "M9 3.500h6v3.500H9z", "M9 12h6", "M9 15.500h6"],
  splitright: ["M3.5 5h17v14h-17z", "M12 5v14", "M16.300 10v4", "M14.300 12h4"], splitdown: ["M3.5 5h17v14h-17z", "M3.5 12h17", "M12 13.800v3.600", "M10.200 15.600h3.600"],
  filter: ["M3.5 5h17l-6.6 7.5V19l-3.8-2v-4.5z"],
  star: ["M12 3.5l2.6 5.5 6 .8-4.4 4.2 1.1 6L12 17.1 6.7 20l1.1-6-4.4-4.2 6-.8z"],
};
// other names for the same picture, such as the kinds of devices
const SAME = {workstation: "screen", access_point: "wifi", ups: "battery", storage: "archive", other: "cube", clock: "waiting", inventory: "archive", ports: "switch", warning: "attention", check: "healthy", wrench: "tools", edit: "pencil", sites: "destination"};
const NS = "http://www.w3.org/2000/svg";
const paths = name => PATHS[name] || PATHS[SAME[name]];
export const has = name => !!paths(name);
export function shape(name) {
  const g = document.createElementNS(NS, "g");
  for (const d of paths(name) || PATHS.app) { const p = document.createElementNS(NS, "path"); p.setAttribute("d", d); g.append(p); }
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
