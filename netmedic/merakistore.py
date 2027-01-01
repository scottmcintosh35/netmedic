"""meraki.db: what NetMedic has read from Cisco Meraki, and how it changed over time.

part    organizations, networks, devices, switch ports, stacks and VPN connections, as in virt.db. A number stays the same for as long as the thing exists.
point   measured values of devices by the hour and by the day. Values of single ports come from Meraki when somebody looks: it keeps them for a month.
client  what is connected to the network, one row for each hardware address in each network.
seat    where a client was connected, from when to when. This answers "where was this device before?".
happen  what changed at a port: link, speed, power, VLAN, errors, a client that moved or has another address.
wire    connections between devices, as LLDP and CDP tell them.
job     when each kind of information was read, and what came of it.

Since 1.13.1, in tables that 1.13.0 leaves alone:
sync, line   each synchronization, and what was read or went wrong in it.
alert   the alerts of Cisco Meraki, also those that are over. A number stays the same.
remark  what people have decided here: an alert that is acknowledged or suppressed, a pair that is known to be incomplete, the name of a client. word: the history of it.
fail    tries to connect to a wireless network that failed, added up by the hour.
attempt how many tries of a client worked and failed in the last day, and when one worked last.
signal  the last measurement of how well a client is heard, or why there is none.
span    traffic and errors of a port by the hour.
finding problems that NetMedic has recognized, from when to when, with the values that they rest on.

Since 1.20.0, for the history of the configuration (merakiconf.py):
conf    a copy of one part of the configuration, encrypted, with the time when it was seen first and last. begun: there was nothing to compare it with.
conf_log the change log of Cisco Meraki, encrypted. conf_read: when each part was asked for. conf_key: the encrypted key of the fingerprints.
"""
import json

from .virtstore import DAY, HOUR, Virt

FILE, SERVICE = "meraki.db", "meraki"
TABLES = ["""
CREATE TABLE part (id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, live TEXT NOT NULL DEFAULT '{}', first REAL NOT NULL, last REAL NOT NULL, gone REAL, missing INTEGER NOT NULL DEFAULT 0, UNIQUE (service, kind, ref));
CREATE INDEX part_kind ON part (kind, gone);
CREATE TABLE series (id INTEGER PRIMARY KEY, part INTEGER NOT NULL, metric TEXT NOT NULL, UNIQUE (part, metric));
CREATE TABLE point (series INTEGER NOT NULL, span INTEGER NOT NULL, start INTEGER NOT NULL, n INTEGER NOT NULL, total REAL NOT NULL, top REAL NOT NULL, PRIMARY KEY (series, span, start)) WITHOUT ROWID;
CREATE INDEX point_age ON point (span, start);
CREATE TABLE client (net TEXT NOT NULL, mac TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL, user TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '', vlan TEXT NOT NULL DEFAULT '', ssid TEXT NOT NULL DEFAULT '', wired INTEGER NOT NULL,
  serial TEXT NOT NULL DEFAULT '', port TEXT NOT NULL DEFAULT '', online INTEGER NOT NULL, first REAL, last REAL, maker TEXT NOT NULL DEFAULT '', os TEXT NOT NULL DEFAULT '', sent REAL, recv REAL, PRIMARY KEY (net, mac)) WITHOUT ROWID;
CREATE INDEX client_place ON client (serial, port);
CREATE INDEX client_mac ON client (mac);
CREATE INDEX client_ip ON client (ip);
CREATE TABLE seat (id INTEGER PRIMARY KEY, net TEXT NOT NULL, mac TEXT NOT NULL, serial TEXT NOT NULL, port TEXT NOT NULL, wired INTEGER NOT NULL, ip TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', vlan TEXT NOT NULL DEFAULT '', ssid TEXT NOT NULL DEFAULT '', start REAL NOT NULL, last REAL NOT NULL, end REAL);
CREATE INDEX seat_open ON seat (net, mac, end);
CREATE INDEX seat_mac ON seat (mac, start);
CREATE INDEX seat_place ON seat (serial, port, start);
CREATE INDEX seat_ip ON seat (ip);
CREATE TABLE happen (id INTEGER PRIMARY KEY, time REAL NOT NULL, kind TEXT NOT NULL, serial TEXT NOT NULL, port TEXT NOT NULL DEFAULT '', mac TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', before TEXT NOT NULL DEFAULT '', after TEXT NOT NULL DEFAULT '');
CREATE INDEX happen_time ON happen (time);
CREATE INDEX happen_place ON happen (serial, port, time);
CREATE INDEX happen_mac ON happen (mac, time);
CREATE TABLE wire (net TEXT NOT NULL, a TEXT NOT NULL, aport TEXT NOT NULL, b TEXT NOT NULL, bport TEXT NOT NULL, bname TEXT NOT NULL DEFAULT '', how TEXT NOT NULL, seen REAL NOT NULL, PRIMARY KEY (net, a, aport, b, bport)) WITHOUT ROWID;
CREATE INDEX wire_b ON wire (b);
CREATE TABLE job (scope TEXT NOT NULL, name TEXT NOT NULL, tried REAL NOT NULL, worked REAL, error TEXT NOT NULL DEFAULT '', status INTEGER NOT NULL DEFAULT 0, got INTEGER, PRIMARY KEY (scope, name)) WITHOUT ROWID;
CREATE TABLE asked (hour INTEGER PRIMARY KEY, n INTEGER NOT NULL, bad INTEGER NOT NULL, limited INTEGER NOT NULL, waited REAL NOT NULL);
CREATE TABLE event (id INTEGER PRIMARY KEY, service TEXT NOT NULL, part INTEGER, time REAL NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL, severity TEXT NOT NULL, expected INTEGER, told INTEGER NOT NULL DEFAULT 0);
CREATE INDEX event_time ON event (time);
CREATE INDEX event_part ON event (part, time);
"""]
MORE = """
CREATE TABLE IF NOT EXISTS sync (id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, result TEXT NOT NULL, status INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL, failed INTEGER NOT NULL, asked INTEGER NOT NULL, first INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS line (sync INTEGER NOT NULL, n INTEGER NOT NULL, time REAL NOT NULL, state TEXT NOT NULL, name TEXT NOT NULL, place TEXT NOT NULL, got INTEGER, seconds REAL NOT NULL, words TEXT NOT NULL DEFAULT '', PRIMARY KEY (sync, n)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS alert (id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL UNIQUE, same TEXT NOT NULL, org TEXT NOT NULL, net TEXT NOT NULL, type TEXT NOT NULL, category TEXT NOT NULL, kind TEXT NOT NULL, severity TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, links TEXT NOT NULL DEFAULT '[]', serials TEXT NOT NULL DEFAULT '[]', ports TEXT NOT NULL DEFAULT '[]', start REAL, resolved REAL, dismissed REAL, first REAL NOT NULL, last REAL NOT NULL, gone REAL);
CREATE INDEX IF NOT EXISTS alert_open ON alert (gone, resolved, start);
CREATE INDEX IF NOT EXISTS alert_same ON alert (same);
CREATE TABLE IF NOT EXISTS remark (kind TEXT NOT NULL, ref TEXT NOT NULL, value TEXT NOT NULL DEFAULT '', who TEXT NOT NULL, time REAL NOT NULL, until REAL, PRIMARY KEY (kind, ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS word (id INTEGER PRIMARY KEY, time REAL NOT NULL, who TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, what TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', until REAL);
CREATE INDEX IF NOT EXISTS word_ref ON word (kind, ref, time);
CREATE TABLE IF NOT EXISTS fail (hour INTEGER NOT NULL, net TEXT NOT NULL, serial TEXT NOT NULL, mac TEXT NOT NULL, ssid INTEGER NOT NULL, step TEXT NOT NULL, type TEXT NOT NULL, n INTEGER NOT NULL, first REAL NOT NULL, last REAL NOT NULL, PRIMARY KEY (net, hour, serial, mac, ssid, step, type)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS attempt (net TEXT NOT NULL, mac TEXT NOT NULL, time REAL NOT NULL, failed INTEGER NOT NULL, success INTEGER NOT NULL, good REAL, PRIMARY KEY (net, mac)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS signal (net TEXT NOT NULL, mac TEXT NOT NULL, time REAL NOT NULL, state TEXT NOT NULL, why TEXT NOT NULL DEFAULT '', snr REAL, rssi REAL, at REAL, PRIMARY KEY (net, mac)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS fail_mac ON fail (mac, hour);
CREATE INDEX IF NOT EXISTS fail_hour ON fail (hour);
CREATE TABLE IF NOT EXISTS span (port TEXT NOT NULL, hour INTEGER NOT NULL, n INTEGER NOT NULL, down REAL NOT NULL, downtop REAL NOT NULL, up REAL NOT NULL, uptop REAL NOT NULL, watts REAL, packets INTEGER, crc INTEGER, collisions INTEGER, fragments INTEGER, PRIMARY KEY (port, hour)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS span_hour ON span (hour);
CREATE TABLE IF NOT EXISTS finding (key TEXT PRIMARY KEY, kind TEXT NOT NULL, part INTEGER, port TEXT NOT NULL DEFAULT '', mac TEXT NOT NULL DEFAULT '', net TEXT NOT NULL DEFAULT '', severity TEXT NOT NULL, body TEXT NOT NULL, value REAL, begun REAL, first REAL NOT NULL, last REAL NOT NULL, ended REAL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS finding_part ON finding (part, port);
CREATE INDEX IF NOT EXISTS finding_mac ON finding (mac);
CREATE TABLE IF NOT EXISTS conf (id INTEGER PRIMARY KEY AUTOINCREMENT, org TEXT NOT NULL, place TEXT NOT NULL, part TEXT NOT NULL, time REAL NOT NULL, last REAL NOT NULL, mark TEXT NOT NULL, begun INTEGER NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS conf_place ON conf (place, part, id);
CREATE INDEX IF NOT EXISTS conf_time ON conf (time);
CREATE TABLE IF NOT EXISTS conf_log (id INTEGER PRIMARY KEY AUTOINCREMENT, org TEXT NOT NULL, place TEXT NOT NULL, time REAL NOT NULL, mark TEXT NOT NULL, data TEXT NOT NULL, UNIQUE (org, mark));
CREATE INDEX IF NOT EXISTS conf_log_time ON conf_log (time);
CREATE TABLE IF NOT EXISTS conf_read (place TEXT NOT NULL, part TEXT NOT NULL, tried REAL NOT NULL, worked REAL, status INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (place, part)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS conf_key (id INTEGER PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conf_wish (id INTEGER PRIMARY KEY, time REAL NOT NULL)
"""
ALL = ("point", "series", "part", "client", "seat", "happen", "wire", "job", "event", "sync", "line", "alert", "remark", "word", "fail", "attempt", "signal", "span", "finding", "conf", "conf_log", "conf_read", "conf_key", "conf_wish")
SYNCS = 120                                            # synchronizations whose log is kept
FLUTTER = ("link",)                                    # comes with every computer that is switched on and off, so it is kept for a shorter time


class Store(Virt):
    file, schema, tables, words = FILE, 1, TABLES, "The file about Cisco Meraki"

    def _open(self):
        super()._open()
        for sql in MORE.split(";\n"):
            if sql.strip():
                self.db.execute(sql)

    def keep(self, service, kind, rows, now, complete=True, patience=3, within=None):
        """As in Virt, for thousands of parts: only what is different is written. within: only parts whose ref is in it can be missing.
        A reading that is not complete says nothing about what is missing, so it also does not start the counting again."""
        have = {r["ref"]: r for r in self.all("SELECT * FROM part WHERE service = ? AND kind = ?", service, kind)}
        steps, new, gone, same = [], [], [], []
        for ref, (name, data, live) in rows.items():
            old, data, live = have.get(ref), json.dumps(data, sort_keys=True), json.dumps(live, sort_keys=True)
            if not old:
                steps.append(("INSERT INTO part (service, kind, ref, name, data, live, first, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (service, kind, ref, name, data, live, now, now)))
                new.append(ref)
            elif (old["name"], old["data"], old["live"], old["gone"], old["missing"] if complete else 0) != (name, data, live, None, 0):
                steps.append(("UPDATE part SET name = ?, data = ?, live = ?, last = ?, gone = NULL, missing = ? WHERE id = ?", (name, data, live, now, 0 if complete else old["missing"], old["id"])))
            else:
                same.append(old["id"])
        steps += [("UPDATE part SET last = ? WHERE id IN (%s)" % ",".join(map(str, same[i:i + 500])), (now,)) for i in range(0, len(same), 500)]
        for ref, r in have.items():
            if complete and ref not in rows and r["gone"] is None and (within is None or ref in within):
                if r["missing"] + 1 >= patience:
                    steps.append(("UPDATE part SET gone = ?, missing = 0 WHERE id = ?", (now, r["id"])))
                    gone.append(self._part(r))
                else:
                    steps.append(("UPDATE part SET missing = missing + 1 WHERE id = ?", (r["id"],)))
        if steps:
            self.write(*steps)
        ids = {r["ref"]: r["id"] for r in self.all("SELECT ref, id FROM part WHERE service = ? AND kind = ? AND gone IS NULL", service, kind)}
        return ids, [ids[r] for r in new], gone

    def by_ref(self, kind, gone=False):
        return {p["ref"]: p for p in self.parts(kind, gone=gone)}

    def ports_of(self, serial):
        """The ports of one switch, in the order of their numbers."""
        rows = [self._part(r) for r in self.all("SELECT * FROM part WHERE kind = 'port' AND gone IS NULL AND ref >= ? AND ref < ?", serial + "/", serial + "0")]          # "0" is the sign after "/"
        return sorted(rows, key=lambda p: port_order(p["data"].get("port", "")))

    def note_job(self, scope, name, now, error="", status=0, got=None):
        ok = not error
        self.write(("INSERT INTO job VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (scope, name) DO UPDATE SET tried = excluded.tried, worked = ifnull(excluded.worked, worked), error = excluded.error, status = excluded.status, got = ifnull(excluded.got, got)",
                    (scope, name, now, now if ok else None, error[:300], status, got)))

    def note_asked(self, use, now):
        bad = sum(n for c, n in use["codes"].items() if c != "200")
        if use["asked"]:
            self.write(("INSERT INTO asked VALUES (?, ?, ?, ?, ?) ON CONFLICT (hour) DO UPDATE SET n = n + excluded.n, bad = bad + excluded.bad, limited = limited + excluded.limited, waited = waited + excluded.waited", (int(now // HOUR * HOUR), use["asked"], bad, use["limited"], use["waited"])))

    # --- what people have decided

    def remark(self, kind, ref, now):
        """What was decided about this, or None. What had an end is over by itself."""
        r = self.one("SELECT * FROM remark WHERE kind = ? AND ref = ?", kind, ref)
        return r if r and (r["until"] is None or r["until"] > now) else None

    def remarks(self, kind, now):
        return {r["ref"]: r for r in self.all("SELECT * FROM remark WHERE kind = ? AND (until IS NULL OR until > ?)", kind, now)}

    def decide(self, kind, ref, what, who, now, value="", text="", until=None, drop=False):
        """Write a decision down, or take it back (drop). Its history stays."""
        self.write(("DELETE FROM remark WHERE kind = ? AND ref = ?", (kind, ref)) if drop else ("INSERT OR REPLACE INTO remark (kind, ref, value, who, time, until) VALUES (?, ?, ?, ?, ?, ?)", (kind, ref, value, who, now, until)),
                   ("INSERT INTO word (time, who, kind, ref, what, text, until) VALUES (?, ?, ?, ?, ?, ?, ?)", (now, who, kind, ref, what, text[:2000], until)))

    def say(self, kind, ref, who, now, text):
        """A note that decides nothing."""
        self.write(("INSERT INTO word (time, who, kind, ref, what, text) VALUES (?, ?, ?, ?, 'note', ?)", (now, who, kind, ref, text[:2000])))

    def words(self, ref, *kinds):
        return self.all("SELECT time, who, kind, what, text, until FROM word WHERE ref = ? AND kind IN (%s) ORDER BY id DESC LIMIT 100" % ",".join("?" * len(kinds)), ref, *kinds)

    # --- the end of things

    def forget(self, service=SERVICE):
        self.write(*[("DELETE FROM %s" % t, ()) for t in ALL])

    def clean_up(self, now, days, long_days, port_days, fail_days=90, span_days=30, alert_days=730):
        """Hours are kept for days, days for long_days, the history of the ports for port_days, failed tries for fail_days, traffic of ports for span_days, and alerts that are over for alert_days."""
        old = now - port_days * DAY
        self.write(("DELETE FROM point WHERE span = ? AND start < ?", (HOUR, now - days * DAY)), ("DELETE FROM point WHERE span = ? AND start < ?", (DAY, now - long_days * DAY)), ("DELETE FROM event WHERE time < ?", (now - long_days * DAY,)),
                   ("DELETE FROM seat WHERE end < ?", (old,)), ("DELETE FROM happen WHERE time < ?", (old,)), ("DELETE FROM happen WHERE kind IN (%s) AND time < ?" % ",".join("?" * len(FLUTTER)), FLUTTER + (now - min(port_days, 30) * DAY,)),
                   ("DELETE FROM client WHERE last < ?", (old,)), ("DELETE FROM wire WHERE seen < ?", (now - 7 * DAY,)), ("DELETE FROM asked WHERE hour < ?", (now - 32 * DAY,)), ("DELETE FROM part WHERE gone < ?", (now - long_days * DAY,)),
                   ("DELETE FROM fail WHERE hour < ?", (now - fail_days * DAY,)), ("DELETE FROM attempt WHERE time < ?", (now - fail_days * DAY,)), ("DELETE FROM signal WHERE time < ?", (now - 30 * DAY,)), ("DELETE FROM span WHERE hour < ?", (now - span_days * DAY,)), ("DELETE FROM alert WHERE max(ifnull(resolved, 0), ifnull(gone, 0), ifnull(dismissed, 0)) BETWEEN 1 AND ?", (now - alert_days * DAY,)),
                   ("DELETE FROM finding WHERE ended < ?", (now - long_days * DAY,)), ("DELETE FROM remark WHERE until < ?", (now - DAY,)), ("DELETE FROM word WHERE time < ?", (now - max(long_days, alert_days) * DAY,)),
                   ("DELETE FROM sync WHERE id NOT IN (SELECT id FROM sync ORDER BY id DESC LIMIT %d)" % SYNCS, ()), ("DELETE FROM line WHERE sync NOT IN (SELECT id FROM sync)", ()), ("DELETE FROM series WHERE part NOT IN (SELECT id FROM part)", ()), ("DELETE FROM point WHERE series NOT IN (SELECT id FROM series)", ()))
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()


def port_order(text):
    """Ports by their number, not by their letters: 2 before 10. Those of a module (such as 1_C9300-NM-8X_1) come after the plain ones."""
    parts = [int(x) for x in "".join(c if c.isdigit() else " " for c in str(text)).split()]
    return (not str(text).isdigit(), parts, str(text))
