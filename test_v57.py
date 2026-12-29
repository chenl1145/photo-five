""".57 owner 2026-12-29 20:11: NO people generated, five
different camera positions, zero humans every slot."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("PHOTO_FIVE_PROVIDER", "mock")
import app

fails = []
def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)

ver = open(os.path.join(os.path.dirname(__file__),
                        "VERSION")).read().strip()
check(ver == "2026.12.29.58", f"VERSION {ver}")

# fallback shots: all zero-people
for name, shot in app._MERGED_FALLBACK_SHOTS:
    check("NO people" in shot, f"fallback {name} NO people")
    check("original people removed" in shot,
          f"fallback {name} removes originals")

# plan validation forces zero even if planner asks people
raw = {
    "env": "outdoor", "scene": "雪场", "light": "晴天",
    "base_weather": "clear_morning", "base_light": "day",
    "scene_scale": "normal", "subject_material": "snow, signs",
    "has_road": False, "has_vehicles": False,
    "has_water": False, "narrow_pedestrian": False,
    "elements": ["指示牌", "雪地"],
    "stand_zones": [{"id": "z1", "element": "雪地",
                     "surface_type": "grass", "surface": "snow",
                     "position": "center", "actions": ["stand"],
                     "capacity": 4, "scale": "20-30%",
                     "floor": 1, "anchors": ""}],
    "forbid_zones": [], "add_ok": [], "remove_ok": ["原人"],
    "forbid": [],
    "placements": [{"person": True, "count": 3, "zone": "z1",
                    "action": "stand",
                    "who": "three visitors in ski clothes"}
                   for _ in range(5)],
    "slots": [f"Three visitors standing in the snow, slot {i} "
              "variation with different spacing and clothing."
              for i in range(5)],
}
plan = app._validate_plan(raw)
check(plan is not None, "plan validates")
check(all(p["person"] is False and p["count"] == 0
          for p in plan["placements"]),
      "placements forced zero people")
check(all("EMPTY SCENE, ZERO" in s for s in plan["slots"]),
      "every slot EMPTY SCENE lock")
check(all("Three visitors" not in s for s in plan["slots"]),
      "planner people sentences scrubbed to safe lights")

# intended always 0, prompt carries zero-people, no generation
job = app.FusionJob("v57test", "/tmp/pf-v57-test",
                    plan_enabled=True)
job._plan = plan
check([job._intended_people(i) for i in range(5)] == [0]*5,
      "intended_people all zero")
for i in range(5):
    p = job._prompt(plan["slots"][i], slot_idx=i)
    check("ZERO people" in p or "zero humans" in p,
          f"slot{i+1} prompt zero-people lock")
    for bad in ("East Asian", "people truly present",
                "People per slot pool", "add a person",
                "ONE ordinary person", "group of 3 people"):
        check(bad not in p, f"slot{i+1} prompt lacks {bad!r}")
# no-plan prompt too
job2 = app.FusionJob("v57test2", "/tmp/pf-v57-test2",
                     plan_enabled=False)
for i, (name, shot) in enumerate(app._MERGED_FALLBACK_SHOTS):
    p = job2._prompt(shot, slot_idx=i)
    check("zero humans" in p, f"fallback slot{i+1} zero humans")
    check("East Asian" not in p,
          f"fallback slot{i+1} no East Asian")

# gate: intended 0 with detr>=1 fails (redraw path)
check(app._people_count_fails(0, 1) and
      app._people_count_fails(0, 1)[0].startswith(
          "people_count:"),
      "detr>=1 intended0 -> people_count fail")
check(app._people_count_fails(0, 0) == [],
      "detr0 intended0 clean")
# UI copy
check("不生成人物" in app.PAGE and "东亚长相" not in app.PAGE,
      "UI copy zero-people")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
