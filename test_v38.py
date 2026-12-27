#!/usr/bin/env python3
""".38 merged mode (owner 2026-12-27): locked+multi in one,
weather obviously different from base, people fit scene,
anti-AI/anti-copy similarity gate, diag carries gate reasons."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app  # noqa: E402
import error_rules  # noqa: E402
from PIL import Image  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


SRC = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "app.py"), encoding="utf-8").read()

# --- mode mapping + UI ---
for m in ("locked", "multi", "merged", "bogus", None):
    j = app.FusionJob("v38m", tempfile.mkdtemp(), m)
    check(j.mode == "merged" and j.meta["mode"] == "merged",
          f"mode {m!r} maps merged")
check("name=mode" not in app.PAGE, "UI has no mode radio")
check("合并模式" in app.PAGE and "锁场景" in app.PAGE
      and "换机位" in app.PAGE, "UI merged description")
check("input[name=mode]" not in app.PAGE,
      "upload JS does not read mode radio")

# --- weather assignment: every base enum ---
for bw in app._BASE_WEATHERS_OUT:
    ws = app._assign_weathers("outdoor", bw)
    check(len(ws) == 5 and len(set(ws)) == 5
          and not (set(ws) & app._WEATHER_SIMILAR[bw]),
          f"outdoor base {bw} -> 5 distinct non-similar {ws}")
for bw in app._BASE_WEATHERS_IN:
    ws = app._assign_weathers("indoor", bw)
    check(len(ws) == 5 and len(set(ws)) == 5
          and not (set(ws) & app._WEATHER_SIMILAR[bw])
          and all(w in dict(app._WEATHER_POOL_IN) for w in ws),
          f"indoor base {bw} -> 5 distinct indoor {ws}")
check(len(app._WEATHER_POOL_OUT) >= 8
      and len(app._WEATHER_POOL_IN) >= 6, "weather pools sized")
check(app._assign_weathers("semi", "overcast")
      == app._assign_weathers("outdoor", "overcast"),
      "semi uses outdoor pool")

# --- plan fixture: who, group, base_weather ---
PLAN = {
    "env": "outdoor", "scene": "景区广场", "light": "正午强光",
    "base_weather": "midday",
    "elements": ["广场地面", "石碑", "长椅"],
    "add_ok": ["游客"], "remove_ok": ["原人"], "forbid": [],
    "stand_zones": [
        {"id": "z1", "element": "广场地面",
         "surface_type": "platform_existing",
         "surface": "the existing plaza pavement",
         "position": "center-mid", "actions": ["stand", "walk"],
         "capacity": 4, "scale": "15-25%"},
        {"id": "z2", "element": "长椅",
         "surface_type": "bench_seat",
         "surface": "the existing bench",
         "position": "right-mid", "actions": ["sit", "stand"],
         "capacity": 2, "scale": "15-25%"}],
    "forbid_zones": [],
    "placements": [
        {"person": True, "count": 1, "zone": "z1",
         "action": "walk",
         "who": "a middle-aged scenic-spot visitor in a "
                "light jacket strolling and looking at the "
                "stone tablet"},
        {"person": False, "count": 0, "zone": None,
         "action": "none"},
        {"person": True, "count": 3, "zone": "z1",
         "action": "stand",
         "who": "three friends in casual clothes visiting "
                "the scenic spot together, chatting and "
                "pointing at the view"},
        {"person": False, "count": 0, "zone": None,
         "action": "none"},
        {"person": True, "count": 2, "zone": "z2",
         "action": "stand", "who": "backpack man"}],
    "slots": [
        "One visitor strolling on the plaza pavement in side "
        "profile, looking toward the stone tablet.",
        "No people, one matte tote bag resting on the "
        "existing bench, plaza empty and clean.",
        "Three friends standing together on the plaza "
        "pavement chatting, side profiles, natural spacing.",
        "No people and nothing added, the plaza itself, "
        "clutter removed, structures unchanged.",
        "Two visitors walking across the plaza pavement in "
        "side profile, everyday clothes, unposed.",
    ],
}
p = app._validate_plan(PLAN)
check(p is not None, "merged plan validates")
check(p["base_weather"] == "midday"
      and not p["base_weather_unknown"], "base_weather kept")
check(len(p["weathers"]) == 5
      and "midday" not in p["weathers"]
      and "clear_morning" not in p["weathers"],
      "plan weathers exclude base+near")
check("scenic-spot visitor" in p["slots"][0],
      "who used in placement lock")
check("GROUP COHERENCE" in p["slots"][2]
      and "exactly 3 people" in p["slots"][2]
      and "three friends" in p["slots"][2],
      "group lock: who + coherence + exact count")
check("backpack man" not in p["slots"][4]
      and "visitors" in p["slots"][4],
      "template who replaced by scene fallback")
check(p["placements"][2]["who"].startswith("three friends"),
      "placement who recorded")
# missing/illegal base_weather: default + unknown, plan survives
p_bad = app._validate_plan(dict(PLAN, base_weather="sunny"))
check(p_bad is not None and p_bad["base_weather_unknown"]
      and len(p_bad["weathers"]) == 5,
      "illegal base_weather defaults, plan kept")
p_none = app._validate_plan(
    {k: v for k, v in PLAN.items() if k != "base_weather"})
check(p_none is not None and p_none["base_weather_unknown"],
      "missing base_weather defaults, plan kept")
# who missing -> scene-generic, not random persona
plan_cafe = dict(
    PLAN, env="indoor", scene="咖啡馆室内",
    base_weather="indoor_warm",
    placements=[{k: v for k, v in pl.items() if k != "who"}
                for pl in PLAN["placements"]])
p_cafe = app._validate_plan(plan_cafe)
check(p_cafe is not None
      and "cafe guests" in p_cafe["slots"][0]
      and all(w in dict(app._WEATHER_POOL_IN)
              for w in p_cafe["weathers"]),
      "indoor who fallback + indoor weathers")
check(SRC.count("_pick_persona(") == 1,
      "main path never calls _pick_persona (def only)")

# --- prompt assembly: locks per slot, redraw-stable ---
job = app.FusionJob("v38p", tempfile.mkdtemp(), "locked")
job._plan = p
prompts = [job._prompt(p["slots"][i], i) for i in range(5)]
check(all("WEATHER LOCK" in x and "CAMERA LOCK" in x
          for x in prompts), "every slot prompt has locks")
check(all(p["weathers"][i] in prompts[i] for i in range(5)),
      "slot weather id in its lock")
check(len({x.split("CAMERA LOCK:")[1][:60]
           for x in prompts}) == 5, "five cameras distinct")
check("obviously different from the reference weather"
      in prompts[0] and "override any conflicting" in prompts[0],
      "weather lock override wording")
check("MERGED MODE" in prompts[0]
      and "Same field of view" not in prompts[0],
      "merged common, no same-FOV rule")
check(job._prompt(p["slots"][2], 2) == prompts[2],
      "redraw same slot keeps weather/camera")
job._plan = p_cafe
pin = job._prompt(p_cafe["slots"][0], 0)
check("MERGED MODE, INDOOR" in pin and "NEVER add sky" in pin,
      "indoor merged common")

# --- fallback five variants ---
job2 = app.FusionJob("v38f", tempfile.mkdtemp(), "multi")
fb = [job2._prompt(shot, i)
      for i, (_, shot) in enumerate(job2.shots)]
check(len(job2.shots) == 5
      and len({n for n, _ in job2.shots}) == 5,
      "fallback five variants")
check(len(set(app._FALLBACK_WEATHERS)) == 5
      and all(app._FALLBACK_WEATHERS[i] in fb[i]
              for i in range(5)),
      "fallback weathers distinct per slot")
check(all("if the reference already looks like this weather"
          in x.lower() for x in fb),
      "fallback weather shift-if-same wording")
check(len({x.split("CAMERA LOCK:")[1][:60] for x in fb}) == 5,
      "fallback cameras distinct")

# --- composition gate merged skips drift ---
img = Image.new("RGB", (200, 150), (120, 130, 140))
m = {}
error_rules.gate_slot(img, base=img, mode="merged",
                      metrics_out=m)
check(m.get("status") == "skipped:merged_mode",
      "gate_slot merged skips composition drift")
m2 = {}
error_rules.gate_slot(img, base=img, mode="multi",
                      metrics_out=m2)
check(m2.get("status") == "skipped:multi_mode",
      "gate_slot multi legacy behaviour kept")

# --- review new checks + old mock compat ---
def verdict(checks):
    return {"env_seen": "outdoor", "people": 1,
            "checks": checks}


def ok(result="pass"):
    return {"result": result, "confidence": 0.9,
            "evidence": "证据"}


old7 = {n: ok() for n in app._REVIEW_CHECKS[:7]}
v = app._validate_review(verdict(old7))
check(v is not None
      and v["checks"]["weather"]["result"] == "uncertain"
      and v["checks"]["people_fit"]["result"] == "uncertain"
      and "visual_uncertain_weather" in v["uncertain"],
      "old mock missing new checks -> uncertain, not void")
full = dict(old7, weather=ok("fail"), people_fit=ok("fail"))
v2 = app._validate_review(verdict(full))
check("visual_weather" in v2["hard_fails"]
      and "visual_people_fit" in v2["hard_fails"],
      "new checks hard-fail")
check("visual_weather" in app._REVIEW_FIX
      and "visual_people_fit" in app._REVIEW_FIX
      and "too_similar_to_base" in app._REVIEW_FIX,
      "redraw fix sentences present")
check("8. weather" in app._REVIEW_PROMPT
      and "9. people_fit" in app._REVIEW_PROMPT
      and "copied" in app._REVIEW_PROMPT,
      "review prompt weather/people_fit/distinct")
check("plastic" in app._REVIEW_PROMPT
      and "haloed" in app._REVIEW_PROMPT
      and "really there" in app._REVIEW_PROMPT,
      "review ai_look added-object wording")
check("matte" in app._MERGED_COMMON
      and "never glowing" in app._MERGED_COMMON,
      "common anti-AI added-object wording")

# --- similarity gate integration ---
def run_slot_with(out_img):
    j = app.FusionJob("v38s", tempfile.mkdtemp(), "merged",
                      plan_enabled=False)
    j.provider_name = "agnes"  # mock exempt by design
    base = Image.new("RGB", (320, 240), (90, 110, 130))
    for x in range(0, 320, 32):
        for y in range(240):
            base.putpixel((x, y), (40, 50, 60))
    j.base = base
    j.orig = base.copy()
    calls = []

    def fake_edit(name, shot, slot=0, base=None):
        calls.append(slot)
        return out_img.copy()
    j._provider_edit = fake_edit
    j._run_slot_locked(0)
    return j, calls


j_same, calls_same = run_slot_with(
    Image.new("RGB", (320, 240), (90, 110, 130)))
# identical-ish output (stripes removed -> small diff) must
# trigger; use exact base copy for the strict case below
base_copy = Image.new("RGB", (320, 240), (90, 110, 130))
for x in range(0, 320, 32):
    for y in range(240):
        base_copy.putpixel((x, y), (40, 50, 60))
j_same, calls_same = run_slot_with(base_copy)
slot = j_same.meta["slots"][0]
check(slot.get("base_thumb_diff") is not None
      and slot["base_thumb_diff"] < 1.0,
      "base_thumb_diff recorded")
check(any(f.startswith("too_similar_to_base")
          for f in slot.get("gate_fails") or []),
      "identical output triggers too_similar_to_base")
check(len(calls_same) == 2,
      "too similar auto-redraws exactly once")
check(slot["status"] == "needs_review",
      "still similar after redraw -> needs_review")
j_diff, calls_diff = run_slot_with(
    Image.new("RGB", (320, 240), (240, 220, 180)))
slot_d = j_diff.meta["slots"][0]
check((slot_d.get("base_thumb_diff") or 0) >= 10
      and not any(f.startswith("too_similar_to_base")
                  for f in slot_d.get("gate_fails") or []),
      "obviously different output passes similarity gate")
check(len(calls_diff) == 1, "different output no redraw")

# --- diag completeness ---
for token in ("gate_fails", "visual_gate", "visual_bad",
              "face_gate", "visual_ms", "base_thumb_diff",
              "base_weather", "weathers", "weather="):
    check(token in app.PAGE, f"copyDiag carries {token}")

# --- real-run fixes: light-text overrides contradicting enum,
# deterministic slot framing crop, zero-people lock ---
p_kw = app._validate_plan(dict(PLAN, light="阴天漫射光",
                               base_weather="midday"))
check(p_kw["base_weather"] == "overcast"
      and "fog" not in p_kw["weathers"]
      and "after_rain" not in p_kw["weathers"],
      "light text 阴天 overrides midday enum, near weathers out")
check("ZERO people" in p["slots"][1]
      and "far background" in p["slots"][1],
      "zero-people lock covers background")
from PIL import Image as _Im
_grad = _Im.new("RGB", (200, 100))
for _x in range(200):
    for _y in range(100):
        _grad.putpixel((_x, _y), (_x, _y * 2, 128))
check(app._frame_base(_grad, 0) is _grad, "slot1 framing identity")
_f2 = app._frame_base(_grad, 1)
check(_f2.size == _grad.size
      and _f2.getpixel((0, 50)) != _grad.getpixel((0, 50)),
      "slot2 framing crop shifts frame")
check(len(set(app._SLOT_FRAMING)) == 5, "five framings distinct")

# --- QA178 fixes ---
p_neg = app._validate_plan(dict(PLAN, light="晴朗无雾",
                                base_weather="clear_morning"))
check(p_neg["base_weather"] == "clear_morning",
      "negation guard: 晴朗无雾 not fog")
check("fog" not in app._assign_weathers("outdoor", "after_rain"),
      "similar table symmetric: after_rain bans fog")
check(not app._WHO_BAN_RE.search(
    "an adult holding a coffee cup at the cafe counter"),
    "who ban: holding coffee cup not banned")
check(app._WHO_BAN_RE.search(
    "an adult holding a child's hand"),
    "who ban: holding child hand still banned")
check(max(abs(a) for fr in app._SLOT_FRAMING for a in
          (fr[0], fr[1], 1 - fr[2], 1 - fr[3])) <= 0.08,
      "framing crop <=8% per edge (zones stay in frame)")

# --- .40 traffic: original vehicles must not stay ---
check(len(set(app._TRAFFIC_LOCKS)) == 5
      and all("remove" in t and "original vehicles" in t
              for t in app._TRAFFIC_LOCKS),
      "five traffic locks remove original vehicles")
check("movable things are NOT fixed identity" in app._MERGED_COMMON,
      "common: vehicles not fixed identity")
check("traffic" in app._REVIEW_CHECKS
      and "visual_traffic" in app._REVIEW_FIX
      and "10. traffic" in app._REVIEW_PROMPT,
      "review traffic check wired")

# --- QA179 traffic gating ---
_j = app.FusionJob("t41", "/tmp/pf-t41", "merged")
_j._plan = {"env": "outdoor", "scene": "天门山天梯",
            "elements": ["台阶", "香炉"], "add_ok": [],
            "remove_ok": [], "has_road": False,
            "has_vehicles": False,
            "weathers": app._assign_weathers("outdoor", "overcast")}
_lk = _j._weather_camera_locks(1)
check("do NOT add any" in _lk and "ONE different" not in _lk,
      "no-road scene: removal-only traffic lock")
_j._plan.update(has_road=True, has_vehicles=True)
check("ONE different" in _j._weather_camera_locks(1),
      "road scene: vehicle lock injected")
check("still check 4, 5, 8 and 10" in app._REVIEW_PROMPT,
      "review fallback includes traffic")

# --- QA180 suggestions / .42-.43 assertions ---
check("never crushed to" in app._WEATHER_SPEC["night"]
      or "never crushed" in app._WEATHER_SPEC["night"],
      "night spec readable shadows")
check("water stays water" in app._MERGED_COMMON
      and "never invent beach" in app._MERGED_COMMON,
      "foreground surface lock in common")
check("giant" in app._REVIEW_PROMPT
      and "beach/shore" in app._REVIEW_PROMPT,
      "review anchors: water invention + high-viewpoint giant")
import error_rules as _er
from PIL import Image as _I2
import random as _rnd
_rnd.seed(1)
_tex = _I2.new("RGB", (200, 200))
for _x in range(200):
    for _y in range(200):
        _v = _rnd.randint(0, 255)
        _tex.putpixel((_x, _y), (_v, _v, _v))
_flat = _I2.new("RGB", (200, 200), (120, 120, 120))
check("vegetation_oil_smear" in _er.gate_slot(
    _flat, _tex, mode="merged", weather="midday"),
    "oil_smear fires in daylight")
check("vegetation_oil_smear" not in _er.gate_slot(
    _flat, _tex, mode="merged", weather="night"),
    "oil_smear skipped at night")
check("vegetation_oil_smear" in _er.gate_slot(
    _flat, _tex, mode="merged", weather="warm_lamp"),
    "oil_smear not exempt warm_lamp (narrowed)")
_j2 = app.FusionJob("t43", "/tmp/pf-t43", "merged")
_j2._plan = {"env": "outdoor", "scene": "山间步道",
             "elements": ["步道"], "add_ok": [],
             "remove_ok": ["无车辆", "无道路"],
             "has_road": None, "has_vehicles": None,
             "weathers": app._assign_weathers("outdoor", "overcast")}
check("do NOT add any" in _j2._weather_camera_locks(1),
      "traffic keyword negation guard")

check(not app._traffic_keyword_ok(
    {"scene": "scarf carpet shop", "elements": [],
     "add_ok": []}), "car word boundary: scarf/carpet no hit")
check(app._traffic_keyword_ok(
    {"scene": "a car park", "elements": [], "add_ok": []}),
    "car word boundary: real car hits")
check(not app._traffic_keyword_ok(
    {"scene": "not a road here", "elements": [],
     "add_ok": []}), "not negation reaches keyword")

_j3 = app.FusionJob("t46", "/tmp/pf-t46", "merged")
_j3._plan = {"env": "outdoor", "scene": "霓虹夜街",
             "elements": ["道路"], "add_ok": [],
             "remove_ok": [], "has_road": True,
             "has_vehicles": True, "base_weather": "night",
             "weathers": ["clear_morning", "fog", "golden",
                          "after_rain", "overcast"]}
check("DAYLIGHT OVERRIDE" in _j3._weather_camera_locks(0)
      and "neon/sign lights OFF" in _j3._weather_camera_locks(0),
      "night base day weather: daylight override")
_j3._plan.update(has_road=False, has_vehicles=False,
                 base_weather="midday")
check("Foreground boats/ships are movable"
      in _j3._weather_camera_locks(0),
      "boats movable in removal-only lock")

_j3._plan.update(has_road=True, base_weather="night",
                 weathers=["golden", "fog", "clear_morning",
                           "overcast", "after_rain"])
check("DUSK OVERRIDE" in _j3._weather_camera_locks(0)
      and "DAYLIGHT OVERRIDE" not in _j3._weather_camera_locks(0),
      "golden from night: dusk not full daylight")
check("DAYLIGHT OVERRIDE" in _j3._weather_camera_locks(2),
      "clear_morning from night: daylight override")
check("Foreground boats/ships are movable"
      in _j3._weather_camera_locks(0),
      "boats movable even with road")
check(app._traffic_keyword_ok(
    {"scene": "无道路但有马路", "elements": [], "add_ok": []}),
    "finditer: second keyword hit after negation")

check("ignore animals/birds" in app._REVIEW_PROMPT
      and "extra FOREGROUND" in app._REVIEW_PROMPT
      and "intended 0 with people present = FAIL"
      in app._REVIEW_PROMPT,
      "people_fit: animals ignored, fg boundary, na tightened")
check("EMPTY SCENE, ZERO" in app._validate_plan(PLAN)["slots"][1],
      "count=0 empty-scene lock")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
