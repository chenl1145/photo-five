#!/usr/bin/env python3
""".25 physical placement + visual review gate regression.
Run: .venv/bin/python test_v25.py ; exit 0 = all pass."""
import copy
import os
import sys
import tempfile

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


def plan(slots, placements, zones, elements, env="outdoor",
         forbid_zones=None):
    return {"env": env, "scene": "测试", "light": "午后",
            "elements": elements, "stand_zones": zones,
            "forbid_zones": forbid_zones or [],
            "add_ok": [], "remove_ok": ["杂物"], "forbid": [],
            "placements": placements, "slots": slots}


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
FZ = [{"element": "河面", "surface": "the water and lotus leaves",
       "reason": "no support"}]

# lotus pond, no bank: stand_zones=[] valid, all no-people
p = app._validate_plan(plan(LIGHT5, [dict(NO) for _ in range(5)],
                            [], ["河面", "荷叶", "荷花"],
                            forbid_zones=FZ))
check(p is not None and p["stand_zones"] == []
      and all(not x["person"] for x in p["placements"]),
      "lotus no-bank: empty zones valid, all no-people")
check(p["forbid"][0].startswith("不新增建筑结构"),
      "forbid fixed no-new-structure injected")
check("NO people" in p["slots"][0]
      and "never invent stairs" in p["slots"][0],
      "placement lock appended")

# person on water -> downgraded safe template
bad = list(LIGHT5)
bad[0] = ("Morning light, one woman standing on the water "
          "among lotus leaves in side profile, calm pond.")
p = app._validate_plan(plan(
    bad, [{"person": True, "count": 1, "zone": "z9",
           "action": "stand"}] + [dict(NO) for _ in range(4)],
    [], ["河面", "荷叶"], forbid_zones=FZ))
check(p is not None and not p["placements"][0]["person"]
      and "standing on the water" not in p["slots"][0],
      "person on water downgraded")

# existing bridge: walk allowed
BRIDGE_ZONE = [{"id": "z1", "element": "石桥",
                "surface_type": "bridge_deck",
                "surface": "the existing stone bridge deck",
                "position": "center-mid", "actions": ["walk", "stand"],
                "capacity": 2, "scale": "15-25%"}]
slots = list(LIGHT5)
slots[0] = ("Morning light, one woman walking on the existing "
            "stone bridge deck in side profile, pond below.")
p = app._validate_plan(plan(
    slots, [{"person": True, "count": 1, "zone": "z1",
             "action": "walk"}] + [dict(NO) for _ in range(4)],
    BRIDGE_ZONE, ["石桥", "河面", "荷叶"], forbid_zones=FZ))
check(p is not None and p["placements"][0]["person"]
      and "walks on the existing stone bridge deck"
      in p["slots"][0], "existing bridge walk allowed + lock")

# invented bridge / staircase beside elevator -> downgraded
slots = list(LIGHT5)
slots[0] = ("Morning light, add a new wooden bridge over the "
            "pond, one woman walking on it in side profile.")
p = app._validate_plan(plan(
    slots, [{"person": True, "count": 1, "zone": "z1",
             "action": "walk"}] + [dict(NO) for _ in range(4)],
    BRIDGE_ZONE, ["石桥", "河面"], forbid_zones=FZ))
check(not p["placements"][0]["person"],
      "invented bridge downgraded")
ELEV = [{"id": "z1", "element": "电梯",
         "surface_type": "elevator_front",
         "surface": "the floor in front of the existing elevator",
         "position": "center-mid", "actions": ["stand"],
         "capacity": 2, "scale": "30-35%"}]
slots = list(LIGHT5)
slots[0] = ("Warm lobby light, one man walking down the stairs "
            "beside the elevator in side profile, marble floor.")
p = app._validate_plan(plan(
    slots, [{"person": True, "count": 1, "zone": "z1",
             "action": "stand"}] + [dict(NO) for _ in range(4)],
    ELEV, ["电梯", "大理石地面"], env="indoor"))
check(not p["placements"][0]["person"],
      "invented stairs beside elevator downgraded")
slots[0] = ("Warm lobby light, one man standing in front of "
            "the existing elevator waiting, side profile view.")
p = app._validate_plan(plan(
    slots, [{"person": True, "count": 1, "zone": "z1",
             "action": "stand"}] + [dict(NO) for _ in range(4)],
    ELEV, ["电梯", "大理石地面"], env="indoor"))
check(p["placements"][0]["person"]
      and "stands on the floor in front of the existing elevator"
      in p["slots"][0], "elevator-front stand allowed")

# zone element not in elements (invented) dropped; capacity;
# person:false but sentence has woman; old schema rejected
p = app._validate_plan(plan(
    LIGHT5, [dict(NO) for _ in range(5)],
    [{"id": "z1", "element": "木栈道", "surface_type": "dock",
      "surface": "the dock", "position": "mid",
      "actions": ["stand"], "capacity": 2, "scale": "15-25%"}],
    ["河面", "荷叶"]))
check(p is not None and p["stand_zones"] == [],
      "invented zone element dropped")
old = plan(LIGHT5, [dict(NO) for _ in range(5)], [], ["河面"])
del old["stand_zones"], old["placements"]
check(app._validate_plan(old) is None, "old schema rejected")

# prompt assembly carries zones + no-plan guard
job = app.FusionJob("v25", tempfile.mkdtemp(), "locked")
job._plan = app._validate_plan(plan(
    LIGHT5, [dict(NO) for _ in range(5)], [], ["河面", "荷叶"],
    forbid_zones=FZ))
prompt = job._prompt(job._plan["slots"][0])
check("NONE -- add no people" in prompt
      and "never add architectural structures" in prompt,
      "prompt: no-zone + no-structure")
job2 = app.FusionJob("v25b", tempfile.mkdtemp(), "locked")
check("PHYSICAL PLACEMENT" in job2._prompt(job2.shots[0][1]),
      "no-plan prompt physical guard")

# --- visual review gate ---
def verdict(result, conf=0.9, ev="证据"):
    return {"checks": {k: {"result": result if k == "water"
                           else "pass", "confidence": conf,
                           "evidence": ev}
                       for k in app._REVIEW_CHECKS}}


v = app._validate_review(verdict("fail"))
check(v["hard_fails"] == ["visual_water"], "review hard fail")
v = app._validate_review(verdict("fail", conf=0.3))
check(not v["hard_fails"] and v["uncertain"],
      "low-conf fail -> uncertain")
check(app._validate_review({"checks": {}}) is None,
      "review garbage -> None")


def run_job(review_fn):
    job = app.FusionJob("v25r", tempfile.mkdtemp(), "locked")
    job.base = Image.open("test-output/plan23/indoor_base.jpg").convert("RGB")
    job.orig = job.base
    app.REVIEW_FN = review_fn
    try:
        job._run_slot_locked(0)
    finally:
        app.REVIEW_FN = None
    return job.meta["slots"][0]


# fail -> redraw -> pass: done, history kept
calls = {"n": 0}


def fail_then_pass(base, out, ctx):
    calls["n"] += 1
    return verdict("fail" if calls["n"] == 1 else "pass")


slot = run_job(fail_then_pass)
check(calls["n"] == 2 and slot["status"] == "done"
      and slot.get("visual_history")
      and slot.get("visual_gate") == "pass",
      f"visual fail redraw pass ({slot['status']})")
# fail -> fail: needs_review, exactly 2 generations
calls["n"] = 0
slot = run_job(lambda b, o, c: (calls.__setitem__(
    "n", calls["n"] + 1), verdict("fail"))[1])
check(calls["n"] == 2 and slot["status"] == "needs_review"
      and "visual_water" in slot["gate_fails"],
      "visual fail twice -> needs_review")
# unverified: done, marked, not silent
slot = run_job(lambda b, o, c: None)
check(slot["status"] == "done"
      and slot.get("visual_gate") == "unverified",
      "review unverified marked, done")
# uncertain: needs_review, no redraw
calls["n"] = 0
slot = run_job(lambda b, o, c: (calls.__setitem__(
    "n", calls["n"] + 1), verdict("uncertain"))[1])
check(calls["n"] == 1 and slot["status"] == "needs_review",
      "uncertain -> needs_review no redraw")

print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
