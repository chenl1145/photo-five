#!/usr/bin/env python3
""".54 Pickle seq1972: slot4 exposure floor + focal/viewpoint
binding (tele only close slots 2/5, ultra only wide 1/3/4)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app
from PIL import Image as _Im
import numpy as _np
fails = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label)
    if not c: fails.append(label)

# focal binding over many seeds
tele_slots, ultra_slots, focals = set(), set(), []
for seed in range(300):
    for i, p in enumerate(app._pick_phone_profiles(f"s{seed}")):
        f = p["params"]["focal_mm"]; focals.append(f)
        if f >= 70:
            tele_slots.add(i)
            check("TELEPHOTO COMPRESSION" in p["desc"],
                  "tele desc carries compression") if seed == 0 else None
        if f <= 16:
            ultra_slots.add(i)
check(tele_slots <= {1, 4}, f"tele only close slots2/5: {sorted(tele_slots)}")
check(tele_slots == {1, 4}, "tele occurs on both close slots")
check(ultra_slots <= {0, 2, 3}, f"ultra only wide slots1/3/4: {sorted(ultra_slots)}")
check(all(13 <= f <= 16 or 23 <= f <= 28 or 70 <= f <= 85 for f in focals),
      "focal bands intact")
main = sum(1 for f in focals if 23 <= f <= 28) / len(focals)
check(0.55 < main < 0.85, f"main focal dominant {main:.2f}")

# exposure floor: crushed daytime lifted, bright untouched,
# night mild only when heavily crushed
dark = _Im.new("RGB", (200, 200), (18, 18, 20))
for x in range(100, 200):
    for y in range(200):
        dark.putpixel((x, y), (170, 165, 155))
lifted = app._exposure_floor(dark, "daytime")
check(lifted.getpixel((10, 10))[0] > 40,
      f"daytime black shadow lifted {lifted.getpixel((10,10))}")
check(abs(lifted.getpixel((150, 10))[0] - 170) <= 2,
      "daytime highlights untouched")
bright = _Im.new("RGB", (200, 200), (150, 148, 140))
check(app._exposure_floor(bright, "daytime").getpixel((5, 5)) == (150, 148, 140),
      "bright daytime frame unchanged")
night = _Im.new("RGB", (200, 200), (12, 12, 16))
nl = app._exposure_floor(night, "night")
check(12 < nl.getpixel((5, 5))[0] < 45,
      f"night crushed mildly lifted {nl.getpixel((5,5))}")
check(app._exposure_floor(dark, None).getpixel((10, 10))[0] == 18,
      "no mode = no lift (rollback)")

# locks carry exposure floor + set exposure_mode per weather
import tempfile
job = app.FusionJob("v54test", tempfile.mkdtemp())
job._plan = {"env": "outdoor", "base_weather": "overcast",
             "weathers": ["golden", "blue_hour", "clear_morning",
                          "night", "midday"]}
for i in range(5):
    lk = job._weather_camera_locks(i)
    check("EXPOSURE FLOOR LOCK" in lk, f"slot{i+1} exposure lock")
    if i in (0, 2, 4):
        check("DAYTIME slot" in lk and "NEVER" in lk
              and "night-black" in lk, f"slot{i+1} daytime floor wording")
        check(job._phone_picks[i].get("exposure_mode") == "daytime",
              f"slot{i+1} exposure_mode daytime")
    if i == 3:
        check(job._phone_picks[i].get("exposure_mode") == "night",
              "slot4 night mode")
        check("never" in lk and "pure black" in lk,
              "slot4 night shadow floor wording")
ver = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "VERSION")).read().strip()
check(ver == "2026.12.29.58", f"VERSION {ver}")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
