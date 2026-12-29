#!/usr/bin/env python3
""".55 general fixes from the six-class v54 run:
1 day/night identity weather pools, 2 closeup scene_scale
(narrow warp + material lock + no people), 3 hard people
count (prompt + DETR gate + empty-unverified flag),
4 fog/blue_hour semantic locks, 5 dark-edge wedge gate,
6 focal differentiation guarantee, 7 indoor far subject
floor. No per-image patches."""
import io, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app
import error_rules as er
from PIL import Image as _Im
fails = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label)
    if not c: fails.append(label)

# --- 1 day/night identity assignment ---
for bw in app._BASE_WEATHERS_OUT:
    ws = app._assign_weathers("outdoor", bw)
    bl = app._base_light_of(bw)
    classes = {app._WEATHER_LIGHT_CLASS[w] for w in ws}
    check(len(ws) == 5 and len(set(ws)) == 5,
          f"{bw}({bl}) -> 5 distinct {ws}")
    if bl == "night":
        check(classes <= {"night", "dusk"}
              and "golden" not in ws
              and not (classes & {"day"}),
              f"night base stays night {ws}")
    if bl == "day":
        check("night" not in classes,
              f"day base {bw} draws no night {ws}")
    if bl == "dusk":
        check("day" not in classes,
              f"dusk base {bw} draws no day {ws}")
check(app._assign_weathers("outdoor", "night") ==
      ["blue_hour", "night_rain", "night_fog",
       "night_clear", "night_warm"],
      "night five = blue/rain/fog/clear/warm night")
check(all(w in app._WEATHER_SPEC for w in
          app._FALLBACK_WEATHERS_NIGHT),
      "night fallback specs exist")
_dark = _Im.new("RGB", (200, 200), (15, 12, 20))
_bright = _Im.new("RGB", (200, 200), (170, 165, 155))
check(app._estimate_base_light(_dark) == "night"
      and app._estimate_base_light(_bright) == "day",
      "base_light pixel estimate night/day")
# night gamma lift: black stays black, shadows gain, no grey wash
_night = _Im.new("RGB", (200, 200), (12, 12, 16))
_nl = app._exposure_floor(_night, "night")
check(12 < _nl.getpixel((5, 5))[0] < 45,
      f"night shadow gamma-lifted {_nl.getpixel((5,5))}")
_black = _Im.new("RGB", (200, 200), (0, 0, 0))
check(app._exposure_floor(_black, "night").getpixel((5, 5))
      == (0, 0, 0), "pure black stays black (no grey wash)")

# --- plan fixture helper ---
def plan_raw(env="outdoor", bw="overcast", bl=None, ss=None,
             zones=True, person_slots=(0, 2, 4)):
    placements, slots = [], []
    for i in range(5):
        person = i in person_slots
        placements.append({
            "person": person, "count": 2 if person else 0,
            "zone": "z1" if person else None,
            "action": "stand" if person else "none",
            "who": "two visitors in everyday casual clothes "
                   "standing and looking at the scene together"
                   if person else ""})
        slots.append(
            "Two visitors stand on the existing stone "
            "platform looking at the view, side profile, "
            "natural spacing and everyday clothes."
            if person else
            "The place itself with nothing added, original "
            "people removed, existing structures exactly "
            "as they are in the reference photo.")
    raw = {"env": env, "scene": "测试场景", "light": "柔和光",
           "base_weather": bw,
           "elements": ["石平台", "岩石", "竹叶"],
           "stand_zones": ([{"id": "z1", "element": "石平台",
                             "surface_type": "platform_existing",
                             "surface": "the existing stone platform",
                             "position": "center-mid",
                             "actions": ["stand"],
                             "capacity": 4, "scale": "15-25%"}]
                           if zones else []),
           "forbid_zones": [], "add_ok": [], "remove_ok": [],
           "forbid": [], "placements": placements,
           "slots": slots,
           "subject_material": "wet grey rock and bamboo leaves"}
    if bl: raw["base_light"] = bl
    if ss: raw["scene_scale"] = ss
    return raw

# night plan: base_light forced night even if planner says day
pn = app._validate_plan(plan_raw(bw="night", bl="day"))
check(pn["base_light"] == "night"
      and all(app._WEATHER_LIGHT_CLASS[w] != "day"
              for w in pn["weathers"]),
      f"night plan identity {pn['base_light']} {pn['weathers']}")
# day plan never night
pd = app._validate_plan(plan_raw(bw="midday"))
check(pd["base_light"] == "day"
      and all(app._WEATHER_LIGHT_CLASS[w] != "night"
              for w in pd["weathers"]),
      f"day plan no night {pd['weathers']}")

# --- 2 closeup: people forced out, material carried ---
pc = app._validate_plan(plan_raw(ss="closeup"))
check(pc["scene_scale"] == "closeup"
      and all(not p["person"] and p["count"] == 0
              for p in pc["placements"]),
      "closeup placements all zero people")
check(pc["subject_material"] ==
      "wet grey rock and bamboo leaves",
      "closeup subject_material carried")
# no stand zone outdoors -> closeup fallback
pz = app._validate_plan(plan_raw(zones=False,
                                person_slots=()))
check(pz["scene_scale"] == "closeup",
      "no-environment outdoor fallback = closeup")

# --- 2/7 quads ---
def qwidth(q): return max(x for x, y in q) - min(x for x, y in q)
def qheight(q): return max(y for x, y in q) - min(y for x, y in q)
for i in range(5):
    qc = app._quad_for(i, "closeup")
    qn = app._quad_for(i, "normal")
    _disp = lambda q: max(abs(x - ix) + abs(y - iy)
                          for (x, y), (ix, iy) in
                          zip(q, app._IDENTITY_QUAD))
    check(_disp(qc) < _disp(qn),
          f"slot{i+1} closeup quad displacement "
          f"{_disp(qc):.2f} < normal {_disp(qn):.2f}")
check(qwidth(app._quad_for(0, "closeup")) >= 0.85,
      f"closeup slot1 subject width "
      f"{qwidth(app._quad_for(0, 'closeup')):.2f} >= 0.85")
qi = app._quad_for(0, "normal", env="indoor")
check(qwidth(qi) >= 0.75 and qheight(qi) >= 0.75,
      f"indoor far subject floor w={qwidth(qi):.2f} "
      f"h={qheight(qi):.2f} >= 0.75")
check(app._quad_for(0, "normal") == app._VIEWPOINT_QUADS[0],
      "normal outdoor quad unchanged")
_w = app._warp_base(_bright, 0, scene_scale="closeup")
check(_w.size == _bright.size, "closeup warp canvas")

# --- locks: night identity / closeup / people count ---
job = app.FusionJob("v55test", tempfile.mkdtemp())
job._plan = dict(pn, env="outdoor", has_road=True,
                 has_vehicles=True, has_water=False,
                 narrow_pedestrian=False, elements=[])
lk = job._weather_camera_locks(0)
check("NIGHT IDENTITY LOCK" in lk and "NO daylight" in lk,
      "night identity lock in prompt")
check("PEOPLE COUNT LOCK: exactly 2 people" in lk
      and "no extra tourists" in lk,
      "person slot hard count lock")
lk0 = job._weather_camera_locks(1)
check("PEOPLE COUNT LOCK: ZERO people" in lk0
      and "empty of people" in lk0,
      "empty slot zero-people lock")
job._plan = dict(pc, env="outdoor", has_road=True,
                 has_vehicles=True, has_water=False,
                 narrow_pedestrian=False, elements=[])
lkc = job._weather_camera_locks(0)
check("CLOSEUP" in lkc
      and "wet grey rock and bamboo leaves" in lkc
      and "NEVER invent a building, street" in lkc,
      "closeup material continuation lock")
check("never add any car" in lkc,
      "closeup traffic lock adds nothing")
check("EMPTY SCENE, ZERO" in pc["slots"][0]
      and "empty of people" in pc["slots"][0]
      and "remove ALL original people" in pc["slots"][0],
      "empty placement lock wording")
check("HARD COUNT CAP" in pd["slots"][0]
      and "at most 2 people" in pd["slots"][0],
      "person placement count cap wording")

# --- 4 weather semantics ---
check("visibility clearly short" in app._WEATHER_SPEC["fog"]
      and "NOT fog" in app._WEATHER_SPEC["fog"],
      "fog semantic criteria in spec")
check("DEEP blue" in app._WEATHER_SPEC["blue_hour"]
      and "lamps/windows/signs ON" in
      app._WEATHER_SPEC["blue_hour"],
      "blue_hour semantic criteria in spec")
check("base_light=night" in app._REVIEW_PROMPT
      and "target fog FAILs" in app._REVIEW_PROMPT
      and "target blue_hour FAILs" in app._REVIEW_PROMPT,
      "review weather identity+semantic criteria")
check("no distant-passer-by exemption" in app._REVIEW_PROMPT
      and "intended 0 with people present = FAIL"
      in app._REVIEW_PROMPT,
      "review people count hard, no exemption")

# --- 5 dark edge wedge gate ---
_wedge = _Im.new("RGB", (400, 300), (180, 175, 165))
for x in range(0, 30):
    for y in range(150, 300):
        _wedge.putpixel((x, y), (5, 5, 8))
check(any(f.startswith("dark_edge_wedge")
          for f in er.gate_slot(_wedge, None, mode="merged")),
      "synthetic black wedge flagged")
_clean = _Im.new("RGB", (400, 300), (180, 175, 165))
check(not any(f.startswith("dark_edge_wedge")
              for f in er.gate_slot(_clean, None,
                                    mode="merged")),
      "clean frame no wedge flag")
_nightframe = _Im.new("RGB", (400, 300), (25, 25, 35))
check(not any(f.startswith("dark_edge_wedge")
              for f in er.gate_slot(_nightframe, None,
                                    mode="merged",
                                    weather="night")),
      "uniform night frame no wedge flag")

# --- 6 focal guarantee ---
bad_jobs = 0
focals = []
for seed in range(300):
    picks = app._pick_phone_profiles(f"v55-{seed}")
    fs = [p["params"]["focal_mm"] for p in picks]
    focals += fs
    if all(23 <= f <= 28 for f in fs):
        bad_jobs += 1
    for i, f in enumerate(fs):
        if f >= 70 and i not in (1, 4): bad_jobs += 1
        if f <= 16 and i not in (0, 2, 3): bad_jobs += 1
check(bad_jobs == 0,
      "every job >=1 ultra/tele, binding kept (300 seeds)")
main = sum(1 for f in focals if 23 <= f <= 28) / len(focals)
check(0.55 < main < 0.85, f"main focal dominant {main:.2f}")

# --- 3 DETR people gate integration (mock + injected DETR) ---
job2 = app.FusionJob("v55detr", tempfile.mkdtemp(),
                     plan_enabled=False)
_buf = io.BytesIO()
_Im.new("RGB", (320, 240), (160, 155, 145)).save(_buf, "JPEG")
job2.prepare(_buf.getvalue())
app.DETR_FN = lambda img: 3
try:
    job2._run_slot(1)  # fallback slot2 intended 0
finally:
    app.DETR_FN = None
_s2 = job2.meta["slots"][1]
check(any(f.startswith("people_count") for f in
          _s2.get("gate_fails") or []),
      f"DETR gate flags crowded empty slot {_s2.get('gate_fails')}")
check(_s2["status"] == "needs_review",
      "crowded empty slot needs_review, never done")
check(_s2.get("people_detr") == 3
      and _s2.get("intended_people") == 0,
      "people gate evidence recorded")

ver = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.56", f"VERSION {ver}")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
