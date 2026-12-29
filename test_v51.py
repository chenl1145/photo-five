#!/usr/bin/env python3
""".51 extreme viewpoints (owner 2026-12-29 17:38: five
positions, bigger amplitude, obviously different)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


for name, locks in (("outdoor", app._CAMERA_LOCKS),
                    ("indoor", app._CAMERA_LOCKS_INDOOR)):
    check(all("OBVIOUSLY different" in t for t in locks),
          f"{name}: every lock says obviously different")
    check("SMALL" in locks[0] and "LARGE" in locks[1]
          and "bottom HALF" in locks[2]
          and "LEFT QUARTER" in locks[3]
          and "steeply DOWN" in locks[4],
          f"{name}: extreme subject scale/position per slot")
    check("trapezoid" in locks[1],
          f"{name}: slot2 side trapezoid perspective")

fr = app._SLOT_FRAMING
check(all(max(fr[i][0], fr[i][1], 1 - fr[i][2],
              1 - fr[i][3]) <= 0.10 for i in range(5)),
      "framing trims environment edges only <=10%")
check(fr[2][1] == 0.0,
      "slot3 low-up keeps top/sky (no top crop)")
for i, (x0, y0, x1, y1) in enumerate(fr):
    rx = max(0.0, min(x1, 0.98) - max(x0, 0.02)) / 0.96
    ry = max(0.0, min(y1, 0.95) - max(y0, 0.05)) / 0.90
    check(rx * ry >= 0.88,
          f"slot{i + 1} subject-zone retention {rx * ry:.2f}")

# --- phone pool random picks + params ---
pool = app._PHONE_PROFILES
check(len(pool) >= 12, f"pool >=12 ({len(pool)})")
a = app._pick_phone_profiles("jobA")
b = app._pick_phone_profiles("jobB")
a2 = app._pick_phone_profiles("jobA")
check(len(a) == 5, "pick five slots")
check([p["name"] for p in a] == [p["name"] for p in a2]
      and a[0]["params"] == a2[0]["params"],
      "same seed reproducible")
combos = {tuple(str(p["params"]) for p in
                app._pick_phone_profiles(f"seed{i}"))
          for i in range(20)}
check(len(combos) == 20,
      "different seeds -> different param combos")
check(len({str(p["params"]) for p in a}) == 5,
      "five slots params mutually distinct")
check(all(set(p["params"]) == {
    "focal_mm", "aperture", "iso", "sigma", "wb_offset_k",
    "saturation_pct", "contrast_pct", "sharpen", "jpeg_q",
    "dynamic_range", "night_lift"} for p in a),
    "params carry focal/aperture/iso/wb/sat/con/sharp/jpeg/dr/night")
check(all(13 <= p["params"]["focal_mm"] <= 16
          or 23 <= p["params"]["focal_mm"] <= 28
          or 70 <= p["params"]["focal_mm"] <= 85 for p in a),
      "focal feel main/ultra/tele bands (.52)")
check(all("PHONE DEVICE (randomised)" in p["desc"]
          for p in a),
      "prompt assembled from random params, no fixed kinds")

# --- text margin + boat/car gating in locks ---
import tempfile as _tf
_job = app.FusionJob("v51gate", _tf.mkdtemp(), "merged")
_job._plan = {"env": "outdoor", "base_weather": "overcast",
              "has_road": True, "has_vehicles": False,
              "has_water": False, "narrow_pedestrian": True,
              "elements": ["石碑", "老街"]}
_lk = _job._weather_camera_locks(0)
check("TEXT MARGIN LOCK" in _lk
      and "FULLY inside the frame" in _lk,
      "text margin lock present")
check("NO BOAT LOCK" in _lk, "no water -> no boat lock")
check("NEVER add a car" in _lk,
      "narrow pedestrian -> no car lock")
_job._plan = {"env": "outdoor", "base_weather": "overcast",
              "has_road": True, "has_vehicles": True,
              "has_water": True, "narrow_pedestrian": False,
              "elements": ["river"]}
_lk2 = _job._weather_camera_locks(0)
check("boats/ships are movable" in _lk2
      and "NO BOAT LOCK" not in _lk2,
      "water scene keeps movable-boat lock")

ver = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.58", f"VERSION bumped: {ver}")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
