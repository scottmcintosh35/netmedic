"""meraki.db: what NetMedic has read from Cisco Meraki, and how it changed over time.

part    organizations, networks, devices, switch ports, stacks and VPN connections, as in virt.db. A number stays the same for as long as the thing exists.
point   measured values of devices by the hour and by the day. Values of single ports come from Meraki when somebody looks: it keeps them for a month.
client  what is connected to the network, one row for each hardware address in each network.
seat    where a client was connected, from when to when. This answers "where was this device before?".
happen  what changed at a port: link, speed, power, VLAN, errors, a client that moved or has another address.
wire    connections between devices, as LLDP and CDP tell them.
job     when each kind of information was read, and what came of it.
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
ALL = ("point", "series", "part", "client", "seat", "happen", "wire", "job", "event")
FLUTTER = ("link",)                                    # comes with every computer that is switched on and off, so it is kept for a shorter time


class Store(Virt):
    file, schema, tables, words = FILE, 1, TABLES, "The file about Cisco Meraki"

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

    def forget(self, service=SERVICE):
        self.write(*[("DELETE FROM %s" % t, ()) for t in ALL])

    def clean_up(self, now, days, long_days, port_days):
        """Hours are kept for days, days for long_days, and the history of the ports for port_days."""
        old = now - port_days * DAY
        self.write(("DELETE FROM point WHERE span = ? AND start < ?", (HOUR, now - days * DAY)), ("DELETE FROM point WHERE span = ? AND start < ?", (DAY, now - long_days * DAY)), ("DELETE FROM event WHERE time < ?", (now - long_days * DAY,)),
                   ("DELETE FROM seat WHERE end < ?", (old,)), ("DELETE FROM happen WHERE time < ?", (old,)), ("DELETE FROM happen WHERE kind IN (%s) AND time < ?" % ",".join("?" * len(FLUTTER)), FLUTTER + (now - min(port_days, 30) * DAY,)),
                   ("DELETE FROM client WHERE last < ?", (old,)), ("DELETE FROM wire WHERE seen < ?", (now - 7 * DAY,)), ("DELETE FROM asked WHERE hour < ?", (now - 32 * DAY,)), ("DELETE FROM part WHERE gone < ?", (now - long_days * DAY,)),
                   ("DELETE FROM series WHERE part NOT IN (SELECT id FROM part)", ()), ("DELETE FROM point WHERE series NOT IN (SELECT id FROM series)", ()))
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()


def port_order(text):
    """Ports by their number, not by their letters: 2 before 10. Those of a module (such as 1_C9300-NM-8X_1) come after the plain ones."""
    parts = [int(x) for x in "".join(c if c.isdigit() else " " for c in str(text)).split()]
    return (not str(text).isdigit(), parts, str(text))
