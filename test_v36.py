#!/usr/bin/env python3
""".36: lower quality for speed + anti-AI + persona diversity."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app
import fusion_v3
import providers
import shots_v4

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


# persona pool: distinct, no banned templates as entries
check("pool>=15", len(app._PERSONA_POOL) >= 15)
check("pool distinct", len(set(app._PERSONA_POOL)) == len(app._PERSONA_POOL))
check("pool no backpack template",
      not any("backpack" in p for p in app._PERSONA_POOL))
check("pool no parent-child template",
      not any("holding" in p and "child" in p for p in app._PERSONA_POOL))

# templates de-templated
all_shots = " ".join(s for _, s in fusion_v3.SHOTS + shots_v4.SHOTS)
check("no parent-child shot", "Parent-child" not in all_shots)
check("no backpack shot", "with backpack" not in all_shots)
# .58: people paragraphs cleaned from plan prompt
check("planner bans templates",
      "NEVER default to a lone back-view" not in app._PLAN_PROMPT)
check("planner diversity",
      "PEOPLE FIT THIS SCENE" not in app._PLAN_PROMPT
      and "ZERO PEOPLE" in app._PLAN_PROMPT)
check("anti-ai block", "NOT AI ART" in app._ANTI_AI
      and "plastic" in app._ANTI_AI)

# review ai_look wired
check("review check ai_look", "ai_look" in app._REVIEW_CHECKS)
check("review fix ai_look", "visual_ai_look" in app._REVIEW_FIX)
check("review prompt ai_look", "ai_look" in app._REVIEW_PROMPT)
v = app._validate_review({"checks": {
    n: {"result": "fail" if n == "ai_look" else "pass",
        "confidence": 0.9, "evidence": "塑料感"} for n in app._REVIEW_CHECKS}})
check("ai_look hard fail", v and "visual_ai_look" in v["hard_fails"])

# plan validation injects scene-fit who (.38: no random
# persona pool in main path; street scene -> passers-by)
raw = {
    "env": "outdoor", "scene": "街道", "light": "晴",
    "elements": ["人行道", "长椅"],
    "stand_zones": [
        {"id": "z1", "element": "人行道", "surface_type": "sidewalk",
         "surface": "the existing sidewalk", "position": "left-mid",
         "actions": ["walk", "stand"], "capacity": 3,
         "scale": "20-30%", "floor": 1, "anchors": "door 1.25x"},
        {"id": "z2", "element": "长椅", "surface_type": "bench_seat",
         "surface": "the existing bench", "position": "right-mid",
         "actions": ["sit"], "capacity": 2,
         "scale": "15-25%", "floor": 1, "anchors": "seat knee-high"}],
    "forbid_zones": [], "add_ok": [], "remove_ok": [], "forbid": [],
    "placements": [
        {"person": True, "count": 1, "zone": "z1", "action": "walk"},
        {"person": False, "count": 0, "zone": None, "action": "none"},
        {"person": True, "count": 1, "zone": "z2", "action": "sit"},
        {"person": False, "count": 0, "zone": None, "action": "none"},
        {"person": True, "count": 1, "zone": "z1", "action": "stand"}],
    "slots": [
        "Clear morning light, one person walking on the existing sidewalk, long soft shadows across the pavement.",
        "Overcast light, no people, one matte item resting on the existing bench, muted grey daylight over the street.",
        "Golden hour warm light, one person sitting on the existing bench, long shadows and warm rim light.",
        "After rain wet pavement reflections, no people, light only, wet surfaces everywhere together.",
        "Blue hour deep blue light, one person standing on the existing sidewalk, warm shop glow nearby."],
}
plan = app._validate_plan(raw)
check("plan ok", plan is not None)
if plan:
    # .57: no people generated -- who injection retired
    check("who injected 0 (.57 zero people)",
          not any("People in this slot" in s
                  for s in plan["slots"]))
    check("all slots EMPTY SCENE (.57)",
          all("EMPTY SCENE, ZERO" in s
              for s in plan["slots"]))

# speed tiers in providers source
src = open(os.path.join(os.path.dirname(__file__), "providers.py")).read()
check("cf 768", "oscale = 768 / max(ow, oh)" in src)
check("agnes upload 768/q70", "s = 768 / max(w, h)" in src
      and "quality=70" in src)

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
