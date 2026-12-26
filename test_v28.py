#!/usr/bin/env python3
""".28 Pickle seq1810 fixes: distance exemption scoped to
existing-structure mentions only; but/however resets
negation; bool floor rejected.
Run: python3 test_v28.py ; exit 0 = all pass."""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
import app  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


NO = {"person": False, "count": 0, "zone": None, "action": "none"}
ZONES = [
    {"id": "z1", "element": "一楼地面", "surface_type": "floor",
     "surface": "the existing ground floor",
     "position": "center-mid", "actions": ["stand", "walk"],
     "capacity": 3, "scale": "20-28%", "floor": 1,
     "anchors": "door about 1.25x person height"},
    {"id": "z2", "element": "二楼回廊", "surface_type": "floor",
     "surface": "the existing second-floor gallery floor",
     "position": "right-far", "actions": ["walk", "lean"],
     "capacity": 2, "scale": "10-15%", "floor": 2,
     "anchors": "railing waist-high"},
]
SAFES = [
    "Bright interior light, NO people in this shot, "
    "everything exactly as in the reference photo.",
    "Soft morning interior light, NO people in this shot, "
    "atrium layout and decorations untouched here.",
    "Warm afternoon interior light, NO people in this shot, "
    "both floor plates exactly as in reference.",
    "Even neutral interior light, NO people in this shot, "
    "nothing added, cleaner frame, subject untouched.",
    "Dim evening interior light, NO people in this shot, "
    "calm atmosphere, no new structures invented.",
]
BASE = {"env": "indoor", "scene": "商场中庭", "light": "暖光",
        "elements": ["一楼地面", "二楼回廊"],
        "stand_zones": ZONES, "forbid_zones": [],
        "add_ok": [], "remove_ok": [], "forbid": []}


def plan(slot0):
    raw = copy.deepcopy(BASE)
    raw["slots"] = [slot0] + SAFES[1:]
    raw["placements"] = [
        {"person": True, "count": 1, "zone": "z1",
         "action": "stand"},
        dict(NO), dict(NO), dict(NO), dict(NO)]
    return app._validate_plan(raw)


def kept(slot0):
    p = plan(slot0)
    return p is not None and p["placements"][0]["person"]


# must-fix: positional preposition must not exempt invention
check(not kept("One woman standing beside the new staircase "
               "on the ground floor, warm interior light."),
      "beside the new staircase caught")
check(not kept("One man standing near a new bridge on the "
               "ground floor, warm interior light here."),
      "near a new bridge caught")
check(not kept("One woman on the ground floor, no new bridge "
               "but add a ramp beside her, warm light."),
      "no...but add a ramp caught")
# legit: existing structure mention with distance phrase kept
check(kept("One woman standing on the ground floor behind "
           "the railing line, warm interior light, shops."),
      "behind the railing (existing) kept")
check(kept("One woman standing on the ground floor, never "
           "on the water feature, warm interior light."),
      "negated forbidden support kept")
# bool floor rejected -> defaults 1; floor 0 preserved
raw = copy.deepcopy(BASE)
raw["stand_zones"] = [dict(ZONES[0], floor=True),
                      dict(ZONES[1], floor=0)]
raw["slots"] = SAFES
raw["placements"] = [dict(NO)] * 5
p = app._validate_plan(raw)
check(p["stand_zones"][0]["floor"] == 1
      and p["stand_zones"][1]["floor"] == 0,
      "bool floor->1, floor 0 preserved")
# double turn word must not overshoot a later negation
# (Pickle seq1812): "but wait yet no new bridge" is negated
_s = "but wait yet no new bridge"
check(app._negated_before(_s, _s.index("bridge")),
      "double turn word keeps later negation")
_s = "no new bridge but wait yet add a ramp"
check(not app._negated_before(_s, _s.index("ramp")),
      "double turn word resets earlier negation")
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
