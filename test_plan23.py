#!/usr/bin/env python3
""" .23 scene planner regression: validation, indoor no-sky
scrub, remove guard, prompt assembly, timeout fallback, toggle.
Run: .venv/bin/python test_plan23.py ; exit 0 = all pass."""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
import app  # noqa: E402
from PIL import Image  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


INDOOR = {
    "env": "indoor", "scene": "咖啡馆室内", "light": "暖吊灯加窗光",
    "elements": ["木桌", "吊灯", "菜单牌", "椅子", "吧台"],
    "add_ok": ["咖啡杯", "书", "绿植"],
    "remove_ok": ["杂物", "柜台", "桌椅", "原人"],
    "forbid": ["加天空", "改菜单"],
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
OUTDOOR = dict(INDOOR, env="outdoor", scene="山间瀑布",
               slots=[s.replace("pendant light", "morning sky")
                      for s in INDOOR["slots"]])

# validation + guards
p = app._validate_plan(INDOOR)
check(p is not None and p["env"] == "indoor", "indoor plan validates")
check("柜台" not in p["remove_ok"] and "桌椅" not in p["remove_ok"],
      "remove guard drops counter/furniture")
check("杂物" in p["remove_ok"], "remove keeps clutter")
bad = dict(INDOOR, slots=INDOOR["slots"][:4])
check(app._validate_plan(bad) is None, "4 slots rejected")
bad2 = dict(INDOOR, env="space")
check(app._validate_plan(bad2) is None, "bad env rejected")
dup = dict(INDOOR, slots=[INDOOR["slots"][0]] * 5)
_dup_plan = app._validate_plan(dup)
check(_dup_plan is not None
      and len(set(_dup_plan["slots"])) == 5,
      "duplicate slots downgraded to distinct safe variants (.34)")

# indoor sky scrub
slip = dict(INDOOR, slots=[
    "Golden hour sunset sky through the roof, rain wet ground, "
    "one woman seated left in side profile reading a book."] +
    INDOOR["slots"][1:])
p2 = app._validate_plan(slip)
check(p2 is not None and not app._INDOOR_BAN_RE.search(
    p2["slots"][0]), "indoor slot sky/weather scrubbed")

# parse fenced json
import json as _json
check(app._plan_parse_text("```json\n" + _json.dumps(INDOOR)
                           + "\n```") is not None,
      "fenced json parsed")
check(app._plan_parse_text("not json") is None, "garbage -> None")

# prompt assembly: indoor common, no outdoor weather instruction
job = app.FusionJob("plan23", tempfile.mkdtemp(), "locked")
job._plan = p
prompt = job._prompt(p["slots"][0])
check("NEVER add sky" in prompt
      and "MERGED MODE, INDOOR" in prompt,
      "indoor merged prompt forbids sky (.38)")
check("Change the sky and weather" not in prompt,
      "indoor prompt has no sky-change instruction")
check("SCENE PLAN" in prompt and "咖啡杯" in prompt,
      "plan block in prompt")
check("HARD RULES" in prompt and "front face" in prompt,
      "baseline hard rules kept")
job2 = app.FusionJob("plan23b", tempfile.mkdtemp(), "multi")
job2._plan = p
mp = job2._prompt(p["slots"][1], 1)
check("NEVER add sky" in mp and "CAMERA LOCK" in mp
      and job2.mode == "merged",
      "legacy multi maps merged indoor + camera lock (.38)")
job3 = app.FusionJob("plan23c", tempfile.mkdtemp(), "locked")
fp = job3._prompt(job3.shots[0][1], 0)
check("SCENE PLAN" not in fp and "WEATHER LOCK" in fp
      and "CAMERA LOCK" in fp and "MERGED MODE" in fp,
      "no plan -> merged fallback variant + locks (.38)")

# planner timeout fallback: PLAN_FN slow -> _plan_scene via race
# (PLAN_FN path is direct; simulate worker fallback instead)
job4 = app.FusionJob("plan23d", tempfile.mkdtemp(), "locked")
job4.base = Image.new("RGB", (64, 64))
app.PLAN_FN = lambda img: None
try:
    job4._plan_worker()
finally:
    app.PLAN_FN = None
check(job4.meta["plan"]["status"] == "fallback"
      and job4._plan is None, "planner failure -> fallback meta")
check(job4._plan_done.is_set(), "fallback sets done event")

# planner ok via PLAN_FN
job5 = app.FusionJob("plan23e", tempfile.mkdtemp(), "locked")
job5.base = Image.new("RGB", (64, 64))
app.PLAN_FN = lambda img: INDOOR
try:
    job5._plan_worker()
finally:
    app.PLAN_FN = None
check(job5.meta["plan"]["status"] == "ok"
      and job5.meta["plan"]["env"] == "indoor"
      and job5.meta["slots"][0].get("plan_shot"),
      "planner ok -> meta + slot plan_shot")

# toggle off
job6 = app.FusionJob("plan23f", tempfile.mkdtemp(), "locked",
                     plan_enabled=False)
check(job6.plan_enabled is False
      and job6.meta["plan"]["status"] == "off", "toggle off")

# UI wiring present, JS has no literal-newline breakage marker
check("planToggle" in app.PAGE and "planInfo" in app.PAGE
      and "plan='+plan" in app.PAGE, "UI toggle + summary wired")

print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
