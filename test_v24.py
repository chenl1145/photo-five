#!/usr/bin/env python3
""" .24 Pickle seq1794 regression: late-plan discard, indoor
negation scrub, remove-person preservation, meta lock, planner
stagger/cancel. Run: .venv/bin/python test_v24.py"""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
import app  # noqa: E402
from PIL import Image  # noqa: E402
INDOOR = {
    "env": "indoor", "scene": "咖啡馆室内", "light": "暖吊灯",
    "elements": ["木桌", "椅子", "吧台"], "add_ok": ["咖啡杯"],
    "remove_ok": ["杂物"], "forbid": ["加天空"],
    "stand_zones": [
        {"id": "z1", "element": "椅子", "surface_type": "chair_seat",
         "surface": "the existing chair", "position": "left-mid",
         "actions": ["sit"], "capacity": 1, "scale": "20-30%"},
        {"id": "z2", "element": "吧台", "surface_type": "counter_front",
         "surface": "the floor in front of the existing counter",
         "position": "right-mid", "actions": ["stand"],
         "capacity": 2, "scale": "25-35%"}],
    "forbid_zones": [{"element": "木桌", "surface": "the tabletop",
                      "reason": "no standing"}],
    "placements": [
        {"person": False, "count": 0, "zone": None, "action": "none"},
        {"person": False, "count": 0, "zone": None, "action": "none"},
        {"person": True, "count": 1, "zone": "z1", "action": "sit"},
        {"person": False, "count": 0, "zone": None, "action": "none"},
        {"person": True, "count": 2, "zone": "z2", "action": "stand"}],
    "slots": [
        "Warm pendant light over the left table, a coffee cup "
        "and open book added on the tabletop, clutter removed.",
        "Soft window daylight from the left, no people, a small "
        "vase with flowers on the right table near the window.",
        "Evening lamp warmth, one woman in side profile seated "
        "at the far table reading, face turned away.",
        "Bright morning window light, nothing added, cleaner "
        "frame with corner clutter removed, calm empty cafe.",
        "Dim warm closing-time light, two visitors in side "
        "profile standing at the counter, long soft shadows.",
    ],
}

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


# ② indoor scrub: negation kept, compound fixed, affirmative cut
s = app._scrub_indoor(
    "Warm light, no sky, no rain, street-facing window, "
    "sunset sky glow")
check("no sky, no rain" in s, "negated ban kept verbatim")
check("no interior light" not in s, "negation not inverted")
check("outward-facing window" in s, "street-facing -> outward")
check("sunset" not in s and "sky glow" not in s,
      "affirmative ban scrubbed")
check(app._scrub_indoor("never add rain or snow here")
      == "never add rain or snow here", "never-clause kept")

# ② remove scrub: person kept, protected-only -> clutter
s = app._scrub_remove("Remove original person near the table.")
check("original person" in s and "table" not in s,
      f"remove person preserved ({s!r})")
s = app._scrub_remove("Remove the chair and table from corner.")
check(s.strip().lower().startswith("remove clutter only"),
      f"protected-only -> clutter only ({s!r})")
s = app._scrub_remove("Remove clutter and the sign, add a cup.")
check("clutter" in s and "sign" not in s and "add a cup" in s,
      f"clutter kept sign dropped ({s!r})")
p = app._validate_plan(dict(INDOOR, placements=[
    {"person": True, "count": 1, "zone": "z1", "action": "sit"}]
    + INDOOR["placements"][1:], slots=[
    "Remove original person near the table, warm pendant "
    "light, no sky, no rain, one woman seated left profile."] +
    INDOOR["slots"][1:]))
check(p is not None and "original person" in p["slots"][0]
      and "no sky" in p["slots"][0],
      "validate keeps person + negated ban")

# ① late plan discarded after abort
job = app.FusionJob("v24late", tempfile.mkdtemp(), "locked")
job.base = Image.new("RGB", (64, 64))
gate = threading.Event()


def slow_plan(img):
    gate.wait(5)
    return INDOOR


app.PLAN_FN = slow_plan
try:
    th = threading.Thread(target=job._plan_worker, daemon=True)
    th.start()
    time.sleep(0.2)
    with job._plan_lock:  # simulate run_all timeout abort
        job._plan_aborted = True
        with job.lock:
            job.meta["plan"] = {"status": "fallback",
                                "note": "规划超时/取消，退回规定五变体"}
        job._plan_done.set()
    gate.set()
    th.join(5)
finally:
    app.PLAN_FN = None
check(job._plan is None, "late plan discarded (_plan stays None)")
check(job.meta["plan"]["status"] == "fallback",
      "late plan does not overwrite fallback meta")
check(not job.meta["slots"][0].get("plan_shot"),
      "late plan writes no plan_shot")

# ① on-time plan still commits
job2 = app.FusionJob("v24ok", tempfile.mkdtemp(), "locked")
job2.base = Image.new("RGB", (64, 64))
app.PLAN_FN = lambda img: INDOOR
try:
    job2._plan_worker()
finally:
    app.PLAN_FN = None
check(job2._plan is not None
      and job2.meta["plan"]["status"] == "ok",
      "on-time plan commits")

# ④ race stagger: delayed loser never fires after winner;
# cancel wakes promptly
fired = []
t0 = time.monotonic()
r = app._race_first(
    [lambda: "win",
     lambda: fired.append(1) or "lose"],
    max_wait=5, delays=[0.0, 1.0])
check(r == "win" and not fired
      and time.monotonic() - t0 < 0.8,
      "staggered loser never fires")
cancel = threading.Event()
threading.Timer(0.2, cancel.set).start()
t0 = time.monotonic()
try:
    app._race_first([lambda: time.sleep(5) or "x"],
                    max_wait=10, cancel_event=cancel)
    check(False, "cancel race should raise")
except TimeoutError:
    check(time.monotonic() - t0 < 1.5, "cancel wakes race early")

print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
