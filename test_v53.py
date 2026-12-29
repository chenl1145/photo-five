#!/usr/bin/env python3
""".53 extension-zone completion fix: slot3 blue-sky sticker,
slot1 glyph loss. Fill=directional streak+vignette, locks
forbid sky/solid fill, slot3 trapezoid moderated, slot1 up."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app
from PIL import Image as _Im
fails = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label)
    if not c: fails.append(label)
q = app._VIEWPOINT_QUADS
w1 = q[0][1][0] - q[0][0][0]
check(0.60 <= w1 <= 0.65, f"slot1 subject width ~62%: {w1:.2f}")
wt = q[2][1][0] - q[2][0][0]; wb = q[2][2][0] - q[2][3][0]
check(0.70 <= wt <= 0.78 and wb - wt >= 0.2,
      f"slot3 trapezoid moderated top={wt:.2f} diff={wb-wt:.2f}")
check(all("NEVER fill them with sky" in t and
          "must NOT be visible" in t and
          "continue the SAME scene" in t
          for t in app._WARP_LOCKS),
      "all warp locks forbid sky/solid fill + visible edge")
# fill: edges darker than centre (vignette), not flat
img = _Im.new("RGB", (400, 500), (180, 160, 140))
for x in range(0, 400, 8):
    for y in range(500):
        img.putpixel((x, y), (60, 50, 40))
fill = app._mirror_fill(img, 400, 500)
px = fill.load()
centre = sum(px[200, 250]) / 3
corner = sum(px[4, 4]) / 3
check(corner < centre - 8, f"vignette darkens edge {corner:.0f}<{centre:.0f}")
vals = {px[x, 250] for x in range(0, 400, 17)}
check(len(vals) > 3, "fill not flat solid colour")
# warp still works all slots, marker survives
for i in range(5):
    w = app._warp_base(img, i)
    check(w.size == img.size, f"slot{i+1} warp canvas")
ver = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.56", f"VERSION {ver}")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
