// Presentation only. Each child keeps its original ticket, acknowledgment and mute.
export const severity = n => n >= 15 ? "Critical" : n >= 12 ? "High" : n >= 7 ? "Medium" : "Low";
export const ranks = {Critical: 4, High: 3, Medium: 2, Low: 1};
export const contains = (q, fields) => !q || fields.some(v => String(v ?? "").toLowerCase().includes(q));
export function matches(r, agent, q) {
  return (!agent || agent === r.agent) && contains(q, [r.agent, r.name, r.ip, r.rule, r.title, r.account, r.provider,
    r.source, r.detail, r.cve, r.package, r.app, r.code, ...r.events]);
}
export function problems(rows) {
  const groups = new Map();
  for (const r of rows) {
    const scope = [r.agent, r.current, r.quiet];
    // Group vulnerability alerts by product while keeping each CVE available.
    const product = r.category === "Vulnerability" && (r.package || r.title.match(/^CVE-\d{4}-\d+ affects (.+)$/i)?.[1]);
    const key = JSON.stringify([...scope, ...(r.rollup ? ["guest", r.rollup] : product ? ["product", product] : ["row", r.id])]);
    let g = groups.get(key);
    if (!g) {
      g = {...r, count: 0, children: [], product};
      groups.set(key, g);
    }
    g.children.push(r);
    g.count += r.count;
    g.first = Math.min(g.first, r.first);
    g.last = Math.max(g.last, r.last);
    g.level = Math.max(g.level, r.level);
  }
  return [...groups.values()];
}

export function vulnerabilities(rows, mode, agent, q, level) {
  const groups = new Map();
  for (const v of rows) {
    if (level && (level === "urgent" ? !(ranks[v.severity] >= 3) : level !== v.severity)) continue;
    for (const d of v.details || Object.keys(v.hosts).map(agent => ({agent}))) {
      if (agent && d.agent !== agent) continue;
      const name = v.hosts[d.agent], product = d.package || "Unknown software";
      if (!contains(q, [d.agent, name, product, d.version, v.cve, v.severity])) continue;
      const label = {agent: name + " (" + d.agent + ")", software: product, reference: v.reference, cve: v.cve, severity: v.severity}[mode];
      let g = groups.get(label);
      if (!g) {
        g = {label, severity: v.severity, hosts: new Set(), cves: new Set(), details: []};
        groups.set(label, g);
      }
      g.hosts.add(d.agent);
      g.cves.add(v.cve);
      if ((ranks[v.severity] || 0) > (ranks[g.severity] || 0)) g.severity = v.severity;
      g.details.push({...d, name, product, reference: v.reference, cve: v.cve, severity: v.severity});
    }
  }
  return [...groups.values()];
}
