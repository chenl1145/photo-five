#!/usr/bin/env python3
""".27 floor/scale-anchor planning + floor review check.
Run: .venv/bin/python test_v27.py ; exit 0 = all pass."""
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
LIGHT5 = [
    "Warm atrium light, one woman standing on the ground floor "
    "marble beside the planter, side profile, shops behind.",
    "Bright interior light, NO people in this shot, atrium "
    "balconies and hanging decorations exactly as reference.",
    "Soft window light, one man walking on the second floor "
    "gallery behind the railing, side profile view.",
    "Dim evening lamp light, NO people in this shot, clutter "
    "removed, both floor plates exactly as in reference.",
    "Even neutral light, NO people in this shot, nothing "
    "added, atrium layout and decorations untouched.",
]
ZONES = [
    {"id": "z1", "element": "一楼大理石地面", "surface_type": "floor",
     "surface": "the existing ground-floor marble floor",
     "position": "center-mid", "actions": ["stand", "walk"],
     "capacity": 3, "scale": "20-28%", "floor": 1,
     "anchors": "shop door about 1.25x person height, planter "
                "knee-high"},
    {"id": "z2", "element": "二楼回廊", "surface_type": "floor",
     "surface": "the existing second-floor gallery floor",
     "position": "right-far", "actions": ["walk", "lean"],
     "capacity": 2, "scale": "10-15%", "floor": 2,
     "anchors": "railing waist-high, hanging decor above head"},
]
raw = {"env": "indoor", "scene": "商场中庭", "light": "暖光",
       "elements": ["一楼大理石地面", "二楼回廊", "二楼装饰品",
                    "店铺门"],
       "stand_zones": ZONES, "forbid_zones": [],
       "add_ok": [], "remove_ok": [], "forbid": [],
       "placements": [
           {"person": True, "count": 1, "zone": "z1",
            "action": "stand"},
           dict(NO),
           {"person": True, "count": 1, "zone": "z2",
            "action": "walk"},
           dict(NO), dict(NO)],
       "slots": LIGHT5}
p = app._validate_plan(raw)
check(p is not None and p["stand_zones"][0]["floor"] == 1
      and p["stand_zones"][1]["floor"] == 2,
      "zone floors preserved")
check("on floor 1" in p["slots"][0]
      and "scale anchors: shop door" in p["slots"][0]
      and "never as tall as upper-floor decorations"
      in p["slots"][0], "floor1 lock carries anchors")
check("on floor 2" in p["slots"][2]
      and p["placements"][2]["floor"] == 2,
      "floor2 placement + lock")
# floor clamp + missing floor defaults 1 (old plans still valid)
raw2 = dict(raw)
raw2["stand_zones"] = [dict(ZONES[0], floor=99),
                       {k: v for k, v in ZONES[1].items()
                        if k != "floor"}]
p = app._validate_plan(raw2)
check(p["stand_zones"][0]["floor"] == 20
      and p["stand_zones"][1]["floor"] == 1,
      "floor clamped/defaulted")
# planner prompt carries multi-level + physics rules
for kw in ("MULTI-LEVEL", "floor-2 decorations",
           "PHYSICAL COMMON SENSE", "color temperature",
           "density"):
    check(kw in app._PLAN_PROMPT, f"plan prompt: {kw}")
# review gate floor check
check("floor" in app._REVIEW_CHECKS
      and "visual_floor" in app._REVIEW_FIX
      and "upper-floor decorations" in app._REVIEW_PROMPT,
      "review floor check wired")
v = app._validate_review({"checks": {
    k: {"result": "fail" if k == "floor" else "pass",
        "confidence": 0.9, "evidence": "人比二楼装饰还高"}
    for k in app._REVIEW_CHECKS}})
check(v["hard_fails"] == ["visual_floor"],
      "floor hard fail derived")
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
