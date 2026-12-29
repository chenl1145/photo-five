#!/usr/bin/env python3
""".52 viewpoint pre-warp (owner 2026-12-29: five positions,
big span, instantly tellable; prompt-only barely moved)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app  # noqa: E402
from PIL import Image as _Im  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


quads = app._VIEWPOINT_QUADS
check(len(quads) == 5 and len(set(quads)) == 5,
      "five viewpoint quads distinct")


def area(q):
    return abs(sum(q[i][0] * q[(i + 1) % 4][1]
                   - q[(i + 1) % 4][0] * q[i][1]
                   for i in range(4))) / 2


def cx(q):
    return sum(p[0] for p in q) / 4


def cy(q):
    return sum(p[1] for p in q) / 4


areas = [area(q) for q in quads]
check(areas[0] < 0.4, f"slot1 far: subject area {areas[0]:.2f}")
check(areas[1] > 0.85, f"slot2 close: subject area {areas[1]:.2f}")
check(cx(quads[3]) > 0.58,
      f"slot4 subject right cx={cx(quads[3]):.2f}")
check(cy(quads[0]) > 0.55 and cy(quads[4]) > 0.55,
      "slot1/5 subject low in frame")
# trapezoid directions: slot3 top narrower than bottom,
# slot5 top wider than bottom, slot2 right taller than left
w_top3 = quads[2][1][0] - quads[2][0][0]
w_bot3 = quads[2][2][0] - quads[2][3][0]
check(w_top3 < w_bot3 - 0.2, "slot3 ground-up trapezoid")
w_top5 = quads[4][1][0] - quads[4][0][0]
w_bot5 = quads[4][2][0] - quads[4][3][0]
check(w_top5 > w_bot5 + 0.2, "slot5 high-down trapezoid")
h_left2 = quads[1][3][1] - quads[1][0][1]
h_right2 = quads[1][2][1] - quads[1][1][1]
check(h_right2 > h_left2 + 0.15, "slot2 right-side trapezoid")
# text safety: quad contains whole base; horizontal extent
# of every quad covers >=55% and no quad is a crop of base
check(all(max(p[0] for p in q) - min(p[0] for p in q) >= 0.55
          for q in quads),
      "every quad keeps full base width (no text crop)")

# warp actually transforms: marker image, subject centroid
# moves per slot and differs across slots
img = _Im.new("RGB", (400, 500), (30, 30, 30))
for x in range(150, 250):
    for y in range(200, 300):
        img.putpixel((x, y), (255, 0, 0))
cents = []
for i in range(5):
    w = app._warp_base(img, i)
    check(w.size == img.size, f"slot{i + 1} warp same canvas")
    px = w.load()
    xs = ys = n = 0
    for yy in range(0, 500, 4):
        for xx in range(0, 400, 4):
            r, g, b = px[xx, yy]
            if r > 240 and g < 60 and b < 60:
                xs += xx; ys += yy; n += 1
    cents.append((xs / max(n, 1) / 400, ys / max(n, 1) / 500, n))
check(len({(round(a, 1), round(b, 1)) for a, b, _ in cents}) >= 4,
      f"subject centroid differs per slot {cents}")
check(cents[3][0] > cents[0][0] + 0.02,
      "slot4 centroid right of slot1")
check(all(n > 50 for _, _, n in cents),
      "subject marker survives every warp")

check(len(app._WARP_LOCKS) == 5
      and all("PRE-WARP" in t and "complete" in t
              for t in app._WARP_LOCKS),
      "warp locks tell model to complete extension zones")

# focal bands: main dominant, ultra/tele occasional
focals = [p["params"]["focal_mm"]
          for s in range(60)
          for p in app._pick_phone_profiles(f"f{s}")]
check(all(13 <= f <= 16 or 23 <= f <= 28 or 70 <= f <= 85
          for f in focals), "focal only in three bands")
main = sum(1 for f in focals if 23 <= f <= 28) / len(focals)
check(0.55 < main < 0.85, f"main focal dominant {main:.2f}")
check(any(f < 20 for f in focals) and any(f > 60 for f in focals),
      "ultra-wide and tele both occur")

ver = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.58", f"VERSION bumped: {ver}")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
