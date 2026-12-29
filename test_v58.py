#!/usr/bin/env python3
""".58 Pickle seq1993: frame border gate (four-side black
frame + inset picture-in-picture), text-dense far-slot
shrink cap + sign_text visual check redraw, plan prompt
people paragraphs cleaned."""
import glob, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("PHOTO_FIVE_PROVIDER", "mock")
os.environ.setdefault("PHOTO_FIVE_REVIEW", "off")
import app
import error_rules as er
from PIL import Image as _Im

fails = []
def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)

ver = open(os.path.join(os.path.dirname(__file__),
                        "VERSION")).read().strip()
check(ver == "2026.12.29.58", f"VERSION {ver}")

def frame_fails(p):
    return [f for f in er.gate_slot(
        _Im.open(p).convert("RGB"), None, mode="merged")
        if f.startswith("frame_border")]

# v57 targets hit, clean slots pass
yf = os.path.expanduser("~/workspace/your_files")
for d, bad in (("photo-five-v57-lake", {1, 4, 5}),
               ("photo-five-v57-snow", {3})):
    for i in range(1, 6):
        f = frame_fails(f"{yf}/{d}/slot{i}.jpg")
        check(bool(f) == (i in bad),
              f"{d} slot{i} frame_border={f}")

# corpus 56: only known true frames hit, zero FP
gen = yf + "/photo-five-general"
paths = sorted(glob.glob(gen + "/0*/slot*.jpg")
               + glob.glob(gen + "/v55-*/slot*.jpg")
               + glob.glob(gen + "/bases/*.jpg"))
hits = [p for p in paths if frame_fails(p)]
check(len(paths) == 56, f"corpus 56 ({len(paths)})")
check(hits == [gen + "/05-plaza/slot5.jpg",
                gen + "/v55-night-neon/slot1.jpg"],
      f"corpus hits known frames only: {hits}")

# frame_border is a redraw (doomed) class with a fix sentence
check("frame_border" in app._REVIEW_FIX, "frame fix sentence")
src = open(os.path.join(os.path.dirname(__file__),
                        "app.py")).read()
check('"frame_border",' in src.split("_doomed = [")[1][:400],
      "frame_border in _doomed redraw list")

# text-dense far quad shrink capped vs normal far quad
q_norm = app._quad_for(0)
q_text = app._quad_for(0, text_dense=True)
w_norm = q_norm[1][0] - q_norm[0][0]
w_text = q_text[1][0] - q_text[0][0]
check(w_text > w_norm + 0.1,
      f"text-dense far width {w_text:.2f} > normal {w_norm:.2f}")
check(app._quad_for(1, text_dense=True)
      == app._quad_for(1), "non-far slots unchanged")

# plan parse carries text_dense/sign_text
raw = {
    "env": "outdoor", "scene": "雪场", "light": "晴天",
    "base_weather": "clear_morning", "base_light": "day",
    "scene_scale": "normal", "subject_material": "snow",
    "text_dense": True,
    "sign_text": ["森之舞台", "全景雪道A1", "吉林 ONE"],
    "has_road": False, "has_vehicles": False,
    "has_water": False, "narrow_pedestrian": False,
    "elements": ["指示牌", "雪地"], "stand_zones": [],
    "forbid_zones": [], "add_ok": [], "remove_ok": [],
    "forbid": [],
    "placements": [{"person": False, "count": 0,
                    "zone": None, "action": "none",
                    "who": ""} for _ in range(5)],
    "slots": [f"Empty snow scene variation {i}, sign "
              "untouched, NO people in this shot."
              for i in range(5)],
}
plan = app._validate_plan(raw)
check(plan is not None and plan["text_dense"] is True
      and plan["sign_text"][0] == "森之舞台",
      "plan text_dense/sign_text parsed")

# visual sign_text check: fail -> hard fail (redraw class)
check("sign_text" in app._REVIEW_CHECKS, "sign_text check")
check("visual_sign_text" in app._REVIEW_FIX,
      "sign_text fix sentence")
verdict = app._validate_review({
    "env_seen": "outdoor", "people": 0,
    "checks": {n: {"result": "pass", "confidence": 0.9,
                   "evidence": "ok"}
               for n in app._REVIEW_CHECKS} | {
        "sign_text": {"result": "fail", "confidence": 0.9,
                      "evidence": "牌字乱码"}}})
check(verdict and "visual_sign_text" in verdict["hard_fails"],
      "sign_text fail is hard fail")

# plan prompt people paragraphs cleaned, zero-people kept
pp = app._PLAN_PROMPT
for bad in ("GROUP:", "stand_zones\": up to 4",
            "WHO the people are", "People East Asian",
            "capacity>=3"):
    check(bad not in pp, f"plan prompt lacks {bad!r}")
check("ZERO PEOPLE" in pp and "text_dense" in pp
      and "sign_text" in pp, "plan prompt zero+text keys")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
