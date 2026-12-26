#!/usr/bin/env python3
"""Run every test in parallel, each in its own private network.   python3 tests/run.py [WORD in test name]

PART=2/3 in the environment runs only the second third of them."""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT = 75
COPY = None
if os.geteuid() == 0:
    # The lab's private root user cannot read files in somebody's home folder, so work from a copy.
    COPY = tempfile.mkdtemp(prefix="netmedic-test-")
    shutil.copytree(os.path.dirname(HERE), COPY + "/t")
    subprocess.run(["chown", "-R", "0:0", COPY], check=True)
    HERE = COPY + "/t/tests"


def tests():
    for name in ("test_unit.py", "test_results.py", "test_web.py", "test_access.py", "test_signin.py", "test_monitor.py", "test_manage.py", "test_connect.py", "test_snmp.py", "test_zabbix.py", "test_netbox.py", "test_glpi.py", "test_desk.py", "test_about.py",
                 "test_restricted.py", "test_integrations.py", "test_large.py", "test_ui.py", "test_lab.py"):
        path = os.path.join(HERE, name)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            classes = {c.name: c for c in ast.parse(f.read()).body if isinstance(c, ast.ClassDef)}

        def names(c):                                      # also what a class takes over from others in this file
            for base in c.bases:
                if isinstance(base, ast.Name) and base.id in classes:
                    yield from names(classes[base.id])
            yield from (f.name for f in c.body if isinstance(f, ast.FunctionDef) and f.name.startswith("test_"))
        for c in classes.values():
            for test in dict.fromkeys(names(c)) if c.bases else ():            # without a base, it only lends its tests
                yield path, "%s.%s" % (c.name, test)


def one(job):
    t0 = time.time()
    p = subprocess.Popen([sys.executable, job[0], job[1]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=LIMIT)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, 9)
        out, _ = p.communicate()
        out += b"\nTIMED OUT after %d s" % LIMIT
    return job[1], p.returncode, time.time() - t0, out.decode("utf-8", "replace")


PART, OF = map(int, os.environ.get("PART", "1/1").split("/"))
jobs = [t for t in tests() if len(sys.argv) < 2 or sys.argv[1] in t[1]][PART - 1::OF]
start, failed, skipped = time.time(), [], []
with ThreadPoolExecutor(min(10, max(3, (os.cpu_count() or 2) // 2))) as pool:
    results = list(pool.map(one, jobs))
for name, code, took, out in results:
    if "skipped=" in out:
        skipped.append(name)
    if code:
        failed.append(name)
        print("=" * 78 + "\nFAIL %s (%.0f s)\n%s" % (name, took, out[-1800:]))
if COPY:
    shutil.rmtree(COPY)
slow = max(results, key=lambda r: r[2]) if results else None
print("\n%d passed, %d failed in %.0f s%s" % (len(jobs) - len(failed) - len(skipped), len(failed), time.time() - start,
                                               "; slowest %s, %.0f s" % (slow[0], slow[2]) if slow else ""))
for name in skipped:
    print("  skipped " + name)
for name in failed:
    print("  FAILED " + name)
sys.exit(bool(failed))
