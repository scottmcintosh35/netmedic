"""virt.db: what NetMedic has read from Proxmox VE, Ceph and Proxmox Backup Server, and how it changed over time.

part    everything that has a state: clusters, nodes, guests, storage, disks of Ceph, backup groups. Its number stays the same for as long as it exists.
point   measured values: one row for each hour, and one for each day. Finer curves come from Proxmox itself when somebody looks.
"""
import json

from .store import Database

FILE = "virt.db"
HOUR, DAY = 3600, 86400
TABLES = ["""
CREATE TABLE part (id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, live TEXT NOT NULL DEFAULT '{}', first REAL NOT NULL, last REAL NOT NULL, gone REAL, missing INTEGER NOT NULL DEFAULT 0, UNIQUE (service, kind, ref));
CREATE INDEX part_kind ON part (kind, gone);
CREATE TABLE series (id INTEGER PRIMARY KEY, part INTEGER NOT NULL, metric TEXT NOT NULL, UNIQUE (part, metric));
CREATE TABLE point (series INTEGER NOT NULL, span INTEGER NOT NULL, start INTEGER NOT NULL, n INTEGER NOT NULL, total REAL NOT NULL, top REAL NOT NULL, PRIMARY KEY (series, span, start)) WITHOUT ROWID;
CREATE INDEX point_age ON point (span, start);
CREATE TABLE task (service TEXT NOT NULL, upid TEXT NOT NULL, node TEXT NOT NULL, type TEXT NOT NULL, ref TEXT NOT NULL DEFAULT '', user TEXT NOT NULL DEFAULT '', start REAL NOT NULL, end REAL, status TEXT, PRIMARY KEY (service, upid)) WITHOUT ROWID;
CREATE INDEX task_time ON task (start);
CREATE INDEX task_ref ON task (service, ref, start);
CREATE TABLE event (id INTEGER PRIMARY KEY, service TEXT NOT NULL, part INTEGER, time REAL NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL, severity TEXT NOT NULL, expected INTEGER, told INTEGER NOT NULL DEFAULT 0);
CREATE INDEX event_time ON event (time);
CREATE INDEX event_part ON event (part, time);
CREATE TABLE policy (part INTEGER PRIMARY KEY, policy TEXT NOT NULL, hours INTEGER, verify INTEGER, note TEXT NOT NULL DEFAULT '', who TEXT NOT NULL, time REAL NOT NULL);
CREATE TABLE pairing (guest INTEGER NOT NULL, grp INTEGER NOT NULL, yes INTEGER NOT NULL, who TEXT NOT NULL, time REAL NOT NULL, PRIMARY KEY (guest, grp)) WITHOUT ROWID;
"""]


def read(text):
    try:
        d = json.loads(text or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


class Virt(Database):
    file, schema, tables, words = FILE, 1, TABLES, "The file about the virtualization"

    @staticmethod
    def _part(r):
        return dict(r, data=read(r["data"]), live=read(r["live"]))

    def parts(self, kind, service=None, gone=False):
        """What is there of one kind, with its values. gone: also what does not exist any more."""
        cond, values = ["kind = ?"], [kind]
        if service:
            cond.append("service = ?")
            values.append(service)
        if not gone:
            cond.append("gone IS NULL")
        return [self._part(r) for r in self.all("SELECT * FROM part WHERE %s ORDER BY name COLLATE NOCASE, id" % " AND ".join(cond), *values)]

    def part(self, key):
        r = self.one("SELECT * FROM part WHERE id = ?", key)
        return self._part(r) if r else None

    def keep(self, service, kind, rows, now, complete=True, patience=3):
        """Store what was read. rows: {ref: (name, data, live)}. Something is only gone after so many complete readings without it.

        Returns ({ref: number}, [numbers of what is new], [what is gone now])."""
        have = {r["ref"]: r for r in self.all("SELECT * FROM part WHERE service = ? AND kind = ?", service, kind)}
        steps, new, gone = [], [], []
        for ref, (name, data, live) in rows.items():
            old = have.get(ref)
            data, live = json.dumps(data, sort_keys=True), json.dumps(live, sort_keys=True)
            if old:
                steps.append(("UPDATE part SET name = ?, data = ?, live = ?, last = ?, gone = NULL, missing = 0 WHERE id = ?", (name, data, live, now, old["id"])))
            else:
                steps.append(("INSERT INTO part (service, kind, ref, name, data, live, first, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (service, kind, ref, name, data, live, now, now)))
                new.append(ref)
        for ref, r in have.items():
            if complete and ref not in rows and r["gone"] is None:
                if r["missing"] + 1 >= patience:
                    steps.append(("UPDATE part SET gone = ?, missing = 0 WHERE id = ?", (now, r["id"])))
                    gone.append(self._part(r))
                else:
                    steps.append(("UPDATE part SET missing = missing + 1 WHERE id = ?", (r["id"],)))
        if steps:
            self.write(*steps)
        ids = {r["ref"]: r["id"] for r in self.all("SELECT ref, id FROM part WHERE service = ? AND kind = ? AND gone IS NULL", service, kind)}
        return ids, [ids[r] for r in new], gone

    # --- values over time

    def measure(self, values, now):
        """values: {(number of a part, metric): value}. Each belongs to its hour and to its day."""
        values = {k: float(v) for k, v in values.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        if not values:
            return
        known = {(r["part"], r["metric"]): r["id"] for r in self.all("SELECT * FROM series")}
        fresh = [k for k in values if k not in known]
        if fresh:
            self.write(*[("INSERT OR IGNORE INTO series (part, metric) VALUES (?, ?)", k) for k in fresh])
            known = {(r["part"], r["metric"]): r["id"] for r in self.all("SELECT * FROM series")}
        self.write(*[("INSERT INTO point VALUES (?, ?, ?, 1, ?, ?) ON CONFLICT (series, span, start) DO UPDATE SET n = n + 1, total = total + excluded.total, top = max(top, excluded.top)", (known[k], span, int(now // span * span), v, v))
                     for k, v in values.items() for span in (HOUR, DAY)])

    def curve(self, part, metric, start, end):
        """[(time, mean, highest)]: by the hour for up to two weeks, otherwise by the day."""
        span = HOUR if end - start <= 15 * DAY else DAY
        return [(r["start"], r["total"] / r["n"], r["top"]) for r in self.all("SELECT p.* FROM series s CROSS JOIN point p ON p.series = s.id WHERE s.part = ? AND s.metric = ? AND p.span = ? AND p.start >= ? AND p.start < ? ORDER BY p.start", part, metric, span, start - span, end)]

    def means(self, metric, start, end):
        """{part: (mean, highest, days with values)} of one metric. CROSS JOIN: SQLite shall begin with the few series, not with all values of the time."""
        return {r["part"]: (r["m"], r["top"], r["days"]) for r in self.all("SELECT s.part AS part, sum(p.total) / sum(p.n) AS m, max(p.top) AS top, count(*) AS days FROM series s CROSS JOIN point p ON p.series = s.id WHERE s.metric = ? AND p.span = ? AND p.start >= ? AND p.start < ? GROUP BY s.part", metric, DAY, start, end)}

    # --- events and tasks

    def happened(self, service, now, kind, name, text, severity="information", part=None, expected=None):
        return self.write(("INSERT INTO event (service, part, time, kind, name, text, severity, expected) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (service, part, now, kind, name[:200], text[:500], severity, None if expected is None else int(expected))))

    def forget(self, service):
        """Everything of one connection."""
        mine = "(SELECT id FROM part WHERE service = ?)"
        self.write(("DELETE FROM point WHERE series IN (SELECT id FROM series WHERE part IN %s)" % mine, (service,)), ("DELETE FROM series WHERE part IN %s" % mine, (service,)), ("DELETE FROM policy WHERE part IN %s" % mine, (service,)),
                   ("DELETE FROM pairing WHERE guest IN %s OR grp IN %s" % (mine, mine), (service, service)), *[("DELETE FROM %s WHERE service = ?" % t, (service,)) for t in ("part", "task", "event")])

    def clean_up(self, now, days, long_days, task_days):
        """Hours are kept for days, and days for long_days. What is gone is forgotten with its last values."""
        self.write(("DELETE FROM point WHERE span = ? AND start < ?", (HOUR, now - days * DAY)), ("DELETE FROM point WHERE span = ? AND start < ?", (DAY, now - long_days * DAY)), ("DELETE FROM task WHERE start < ?", (now - task_days * DAY,)),
                   ("DELETE FROM event WHERE time < ?", (now - long_days * DAY,)), ("DELETE FROM part WHERE gone < ?", (now - long_days * DAY,)), ("DELETE FROM series WHERE part NOT IN (SELECT id FROM part)", ()),
                   ("DELETE FROM point WHERE series NOT IN (SELECT id FROM series)", ()), ("DELETE FROM policy WHERE part NOT IN (SELECT id FROM part)", ()), ("DELETE FROM pairing WHERE guest NOT IN (SELECT id FROM part) OR grp NOT IN (SELECT id FROM part)", ()))
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()


