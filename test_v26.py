#!/usr/bin/env python3
""".26 Pickle seq1800 four fixes regression.
Run: .venv/bin/python test_v26.py ; exit 0 = all pass."""
import math
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"

# cv2 lives in the project venv; system python3 lacks it and the
# composition gate then marks every slot needs_review
# (composition_inapplicable:cv2_unavailable), failing status
# assertions for an environment reason, not a code defect.
# Re-exec into .venv once, mirroring app._ensure_cv2_env.
try:
    import cv2  # noqa: F401
except ImportError:
    _venv_py = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            ".venv", "bin", "python")
    if (os.path.exists(_venv_py)
            and os.path.abspath(sys.executable)
            != os.path.abspath(_venv_py)
            and os.environ.get("PHOTO_FIVE_NO_REEXEC") != "1"):
        os.execv(_venv_py, [_venv_py, os.path.abspath(__file__)]
                 + sys.argv[1:])
    raise
import app  # noqa: E402
from PIL import Image  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


def plan(slots, placements, zones, elements, env="outdoor"):
    return {"env": env, "scene": "测试", "light": "午后",
            "elements": elements, "stand_zones": zones,
            "forbid_zones": [], "add_ok": [], "remove_ok": [],
            "forbid": [], "placements": placements,
            "slots": slots}


NO = {"person": False, "count": 0, "zone": None, "action": "none"}
LIGHT5 = [
    "Soft morning light over the pond, NO people in this shot, "
    "lotus flowers and leaves exactly as in the reference.",
    "Bright midday light, NO people in this shot, a dragonfly "
    "above the lotus leaves, water reflections untouched.",
    "Warm afternoon light, NO people in this shot, gentle "
    "ripples, lotus composition exactly preserved.",
    "Overcast soft light, NO people in this shot, nothing "
    "added, cleaner frame with clutter removed.",
    "Dim evening light, NO people in this shot, calm pond "
    "atmosphere, no new structures invented anywhere.",
]
BRIDGE = [{"id": "z1", "element": "石桥",
           "surface_type": "bridge_deck",
           "surface": "the existing stone bridge deck",
           "position": "center-mid", "actions": ["walk", "stand"],
           "capacity": 2, "scale": "15-25%"}]
WALK = [{"person": True, "count": 1, "zone": "z1",
         "action": "walk"}] + [dict(NO) for _ in range(4)]

# negated forbidden placement must not downgrade (seq1800)
slots = list(LIGHT5)
slots[0] = ("Morning light, one woman walking on the existing "
            "stone bridge deck, never standing on the water, "
            "side profile, pond below.")
p = app._validate_plan(plan(slots, WALK, BRIDGE,
                            ["石桥", "河面", "荷叶"]))
check(p["placements"][0]["person"],
      "never standing on water not downgraded")
# affirmative still downgrades
slots[0] = ("Morning light, one woman walking on the existing "
            "stone bridge deck, then standing on the water, "
            "side profile, pond below.")
p = app._validate_plan(plan(slots, WALK, BRIDGE,
                            ["石桥", "河面", "荷叶"]))
check(not p["placements"][0]["person"],
      "affirmative standing on water downgraded")

# far from the railing: distance, not support use
FLOOR = [{"id": "z1", "element": "大理石地面",
          "surface_type": "floor",
          "surface": "the existing marble floor",
          "position": "center-mid", "actions": ["stand"],
          "capacity": 2, "scale": "30-35%"}]
STAND = [{"person": True, "count": 1, "zone": "z1",
          "action": "stand"}] + [dict(NO) for _ in range(4)]
slots = list(LIGHT5)
slots[0] = ("Warm lobby light, one man standing on the marble "
            "floor far from the railing, side profile view.")
p = app._validate_plan(plan(slots, STAND, FLOOR,
                            ["大理石地面", "栏杆"], env="indoor"))
check(p["placements"][0]["person"],
      "far from railing not downgraded")
# index() mismatch: negated ramp early, affirmative ramp later
slots[0] = ("Warm lobby light, no new ramp here, cramped "
            "corner, one man walking down the ramp beside "
            "the elevator, side profile.")
p = app._validate_plan(plan(slots, STAND, FLOOR,
                            ["大理石地面", "电梯"], env="indoor"))
check(not p["placements"][0]["person"],
      "later affirmative ramp downgraded (no index mismatch)")

# conf isfinite: inf/nan fail -> uncertain, never hard
def verdict(result, conf):
    return {"checks": {k: {"result": result if k == "water"
                           else "pass", "confidence": conf,
                           "evidence": "证据"}
                       for k in app._REVIEW_CHECKS}}


for bad_conf in (math.inf, math.nan, True):
    v = app._validate_review(verdict("fail", bad_conf))
    check(not v["hard_fails"] and v["uncertain"],
          f"conf {bad_conf!r} fail -> uncertain")

# hard fail -> redraw -> unverified: needs_review, not silent done
def run_job(review_fn):
    job = app.FusionJob("v26r", tempfile.mkdtemp(), "locked")
    job.base = Image.open(
        "test-output/plan23/indoor_base.jpg").convert("RGB")
    job.orig = job.base
    app.REVIEW_FN = review_fn
    try:
        job._run_slot_locked(0)
    finally:
        app.REVIEW_FN = None
    return job.meta["slots"][0]


calls = {"n": 0}


def fail_then_unverified(base, out, ctx):
    calls["n"] += 1
    return verdict("fail", 0.9) if calls["n"] == 1 else None


slot = run_job(fail_then_unverified)
check(calls["n"] == 2 and slot["status"] == "needs_review"
      and "visual_retry_unverified" in slot["gate_fails"]
      and slot.get("visual_gate") == "unverified",
      f"hard fail redraw unverified -> needs_review "
      f"({slot['status']}, {slot['gate_fails']})")
# first-round unverified still done+marked (no history)
slot = run_job(lambda b, o, c: None)
check(slot["status"] == "done"
      and "visual_retry_unverified" not in slot["gate_fails"],
      "first unverified still done marked")

# semaphore wait polls cancel_event (no 10s hang)
job = app.FusionJob("v26c", tempfile.mkdtemp(), "locked")
job.provider_name = "agnes"
img = Image.new("RGB", (64, 64))


class FakeProv:
    bases = ["https://apihub.agnes-ai.cn/v1"]
    keys = ["k"]

    def available(self):
        return True


old_ag = app._AG
app._AG = lambda timeout=None: FakeProv()
for _ in range(3):
    app._REVIEW_SEM.acquire()
try:
    threading.Timer(0.5, job.cancel_event.set).start()
    t0 = time.monotonic()
    v = job._visual_gate(0, img, img, "shot")
    dt = time.monotonic() - t0
finally:
    for _ in range(3):
        app._REVIEW_SEM.release()
    app._AG = old_ag
check(v.get("unverified") == "review cancelled" and dt < 5,
      f"semaphore cancel early wake ({dt:.1f}s)")

print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
