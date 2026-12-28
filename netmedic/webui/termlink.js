// The way from the server to the terminals of this window: one stream for all of them, because a browser keeps only a few connections open.

/** changed(on): the stream has begun or was lost. */
export function link(changed) {
  const page = [...crypto.getRandomValues(new Uint8Array(16))].map(x => x.toString(16).padStart(2, "0")).join(""), ssh = new Map(), jobs = new Map(), early = new Map(), dropped = new Set();
  let source = null, late = 0, tries = 0, heard = 0, rest = 0, closed = false;
  const busy = () => ssh.size + jobs.size > 0, bytes = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));
  const self = {page, on: true};
  const tell = on => { if (self.on !== on) { self.on = on; changed(on); } };

  function take(e) {
    const key = e.s || e.j, x = e.s ? ssh.get(key) : jobs.get(key);
    if (!key || dropped.has(key)) return;
    if (!x) { const list = early.get(key) || []; if (list.length < 2000) list.push(e); early.set(key, list); return; }          // faster than the answer that names it
    if (e.d) {
      let data = bytes(e.d);
      const twice = x.at - (e.at - data.length);
      if (twice > 0) data = data.subarray(twice);
      x.at = Math.max(x.at, e.at);
      if (data.length) x.bytes(data, e.cut);
    } else if (e.end) { ssh.delete(key); dropped.add(key); x.over(e.end, e.text); }
    else if (e.e) { if (e.n > x.at) { x.at = e.n; x.event(e.e); } }
    else if (e.done) { jobs.delete(key); dropped.add(key); x.done(e.explain); }
  }
  function open() {
    clearTimeout(late); if (source) source.close();
    if (closed || !busy()) { source = null; return; }
    const list = m => [...m].map(([k, x]) => k + ":" + x.at).join(","), mine = new EventSource(`/api/terminal/stream?page=${page}&ssh=${list(ssh)}&jobs=${list(jobs)}`);
    source = mine; heard = Date.now();
    mine.onmessage = ev => { if (source !== mine) return; heard = Date.now(); tries = 0; tell(true); take(JSON.parse(ev.data)); if (!busy()) rest = rest || Date.now(); else rest = 0; };
    mine.onerror = () => { if (source === mine) lost(); };
  }
  function lost() { if (source) source.close(); source = null; if (closed || !busy()) return; tell(false); clearTimeout(late); late = setTimeout(open, Math.min(8000, 500 * 2 ** tries++)); }
  const guard = setInterval(() => {
    if (source && Date.now() - heard > 25000) lost();
    if (source && rest && !busy() && Date.now() - rest > 20000) { source.close(); source = null; rest = 0; }          // nothing to wait for
  }, 5000);
  const back = () => { if (!self.on) { tries = 0; open(); } };
  addEventListener("online", back);
  function join(map, key, x, fresh) {
    dropped.delete(key); map.set(key, x); rest = 0;
    const before = early.get(key) || []; early.delete(key);
    for (const e of before) take(e);
    if ((map.has(key) && !source && self.on) || !fresh) open();          // a session from elsewhere has to be asked for
  }
  return Object.assign(self, {
    session: (key, fresh, {bytes, over}) => join(ssh, key, {at: 0, bytes, over}, fresh),
    job: (key, {event, done}) => join(jobs, key, {at: 0, event, done}, true),
    drop(key) { ssh.delete(key); jobs.delete(key); early.delete(key); dropped.add(key); if (!busy()) { rest = Date.now(); tell(true); } },
    end() { closed = true; clearInterval(guard); clearTimeout(late); removeEventListener("online", back); if (source) source.close(); source = null; ssh.clear(); jobs.clear(); },
  });
}
