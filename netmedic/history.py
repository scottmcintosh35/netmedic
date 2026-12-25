"""Finished runs on disk, so that they survive a restart. One file per run in the data folder, readable only for its owner.

What is stored is already free of passwords and tokens; the settings decide how much is stored and for how long.
"""
import json
import os
import re
import time

from . import settings
from .core import UserError

MAX_BYTES = 4 << 20


class History:
    def __init__(self, data):
        self.folder = os.path.join(data, "history")
        os.makedirs(self.folder, mode=0o700, exist_ok=True)

    def _path(self, run):
        if not re.match(r"^[0-9a-f]{16}$", run):
            raise ValueError(run)
        return os.path.join(self.folder, run + ".json")

    def begin(self, record):
        """Note that a run has started: if netmedic is stopped now, the run is shown as incomplete later."""
        if settings.current()["store_output"] != "none":
            self._write(record)

    def finish(self, record, events):
        """Store a finished run. False if the settings say that nothing is kept."""
        how = settings.current()["store_output"]
        if how == "none":
            self.delete(record["id"])
            return False
        full = dict(record, events=events if how == "full" else None)
        if how == "full" and sum(len(json.dumps(e, default=str)) for e in events) > MAX_BYTES:
            full["events"] = None                      # the result is what matters; do not fill the disk with output
        return self._write(full)

    def _write(self, record):
        try:
            settings.write_json(self._path(record["id"]), json.loads(json.dumps(record, default=str)))
            return True
        except UserError:                              # a full disk must not stop the test itself
            return False

    def read(self, run):
        try:
            with open(self._path(run), encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) and d.get("id") == run and isinstance(d.get("started"), (int, float)) and isinstance(d.get("title"), str) else None
        except (OSError, ValueError):
            return None

    def change(self, run, **values):
        """Correct a stored run; one that is not stored stays that way."""
        d = self.read(run)
        if d:
            self._write(dict(d, **values))

    def load(self):
        """Every stored run without its output, newest first."""
        out = []
        for name in os.listdir(self.folder):
            if name.endswith(".json"):
                d = self.read(name[:-5])
                if d:
                    d["has_output"] = d.pop("events", None) is not None
                    out.append(d)
        return sorted(out, key=lambda d: -d["started"])

    def delete(self, run):
        try:
            os.unlink(self._path(run))
        except (OSError, ValueError):
            pass

    def too_old(self, runs):
        """Which finished runs (objects with id, started, ended) the settings no longer keep."""
        s = settings.current()
        ended = sorted((r for r in runs if r.ended), key=lambda r: -r.started)
        limit = time.time() - s["history_days"] * 86400
        return [r for n, r in enumerate(ended) if n >= s["history_runs"] or r.started < limit]
