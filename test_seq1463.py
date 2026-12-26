#!/usr/bin/env python3
"""seq1463 Cue fixes: gate exception -> pending+gates_error+persist
(not stuck running); meta persist serialized (old snapshot cannot
overwrite new) and failures surfaced on stderr, not swallowed.
Run: .venv/bin/python test_seq1463.py"""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


# --- gate exception: pending + gates_error + disk, re-raised ---
d = tempfile.mkdtemp(prefix="pf-seq1463-")
job = app.FusionJob("seq1463", d, "locked", gates_enabled=True)


def boom():
    raise RuntimeError("gate exploded")


job._apply_gates_locked = boom
try:
    job._apply_gates()
    check(False, "gate exception re-raised")
except RuntimeError:
    check(True, "gate exception re-raised")
check(job.meta["gates_status"] == "pending",
      f"exception leaves pending, not running ({job.meta['gates_status']})")
check("gate exploded" in job.meta.get("gates_error", ""),
      "gates_error recorded")
disk = json.load(open(os.path.join(d, "meta.json")))
check(disk["gates_status"] == "pending"
      and "gate exploded" in disk.get("gates_error", ""),
      "disk meta carries pending+gates_error after exception")

# recovery: next clean round clears gates_error
job2 = app.FusionJob("seq1463b", tempfile.mkdtemp(prefix="pf-seq1463b-"),
                     "locked")
for _sl in job2.meta["slots"]:  # all terminal -> complete round
    _sl["status"] = "failed"
job2.meta["gates_error"] = "stale"
job2._apply_gates()
check(job2.meta["gates_status"] == "complete"
      and "gates_error" not in job2.meta,
      "clean round complete + stale gates_error cleared")

# --- persist concurrency: last writer wins, disk == final meta ---
d3 = tempfile.mkdtemp(prefix="pf-seq1463c-")
job3 = app.FusionJob("seq1463c", d3, "locked", gates_enabled=False)


def writer(n):
    for i in range(30):
        with job3.lock:
            job3.meta["counter"] = (n, i)
        job3._persist_meta()


ts = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
for t in ts:
    t.start()
for t in ts:
    t.join()
with job3.lock:
    job3.meta["counter"] = ("final", 0)
job3._persist_meta()
disk3 = json.load(open(os.path.join(d3, "meta.json")))
check(disk3["counter"] == ["final", 0],
      f"disk meta is final state ({disk3['counter']})")
leftovers = [f for f in os.listdir(d3) if f.startswith(".meta.")]
check(not leftovers, f"no tmp leftovers ({leftovers})")

# --- persist failure: surfaced on stderr, does not raise ---
job4 = app.FusionJob("seq1463d", tempfile.mkdtemp(prefix="pf-seq1463d-"),
                     "locked", gates_enabled=False)
blocker = os.path.join(job4.dir, "blocker")
open(blocker, "w").close()
job4.dir = blocker  # tmp path under a file -> open fails
err = io.StringIO()
with contextlib.redirect_stderr(err):
    job4._persist_meta()  # must not raise
check("meta persist failed" in err.getvalue(),
      f"persist failure on stderr ({err.getvalue().strip()[:80]})")

print("RESULT", "FAIL " + str(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
