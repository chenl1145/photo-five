#!/usr/bin/env python3
""".56 Pickle seq1981 two-medium one-light:
1 dark_edge_wedge wide/symmetric black frame,
2 DETR suspect-high needs_review-only + detr=0 missing,
3 blue_hour day-base semantic alignment."""
import glob, io, os, sys, tempfile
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

# --- 1 wide/symmetric black frame ---
def frame(w=400, h=300, left=0, right=0, top=0, bottom=0,
          centre=(170, 165, 155)):
    im = _Im.new("RGB", (w, h), centre)
    for x in range(left):
        for y in range(h): im.putpixel((x, y), (2, 2, 3))
    for x in range(w - right, w):
        for y in range(h): im.putpixel((x, y), (2, 2, 3))
    for y in range(top):
        for x in range(w): im.putpixel((x, y), (2, 2, 3))
    for y in range(h - bottom, h):
        for x in range(w): im.putpixel((x, y), (2, 2, 3))
    return im
def wedge(im, **kw):
    return [f for f in er.gate_slot(im, None, mode="merged", **kw)
            if f.startswith("dark_edge_wedge")]
check(wedge(frame(left=68, right=64)),
      "pillarbox 17%/16% both sides flagged")
check(wedge(frame(top=30, bottom=28)),
      "letterbox symmetric flagged")
check(wedge(frame(left=64)),
      "single wide band 16% flagged")
_pillar = frame()
for x in range(23):
    for y in range(300):
        _pillar.putpixel((x, y), (24, 20, 16) if (x + y) % 3
                         else (58, 50, 42))
check(not wedge(_pillar),
      "textured foreground pillar 5.7% single side passes")
check(wedge(frame(left=16, right=16)),
      "thin symmetric 4% still caught by segment wedge")
check(not wedge(_Im.new("RGB", (400, 300), (25, 25, 35)),
                weather="night"),
      "uniform night frame passes")

# corpus calibration: general six classes + v55 rerun + bases
gen = os.path.expanduser(
    "~/workspace/your_files/photo-five-general")
paths = sorted(
    glob.glob(gen + "/0*/slot*.jpg")
    + glob.glob(gen + "/v55-*/slot*.jpg")
    + glob.glob(gen + "/bases/*.jpg"))
hits = [p for p in paths
        if wedge(_Im.open(p).convert("RGB"))]
check(len(paths) == 56, f"corpus 56 frames ({len(paths)})")
check(hits == [gen + "/05-plaza/slot5.jpg",
                gen + "/v55-night-neon/slot1.jpg"],
      f"corpus hits = known plaza wedge + night slot1, "
      f"zero FP: {hits}")

# --- 2 DETR suspect / missing ---
f = app._people_count_fails
check(f(0, 32)[0].startswith("people_count_suspect"),
      "detr=32 intended=0 suspect, not redraw class")
check(f(1, 27)[0].startswith("people_count_suspect"),
      "detr=27 intended=1 suspect")
check(f(0, 10)[0].startswith("people_count:"),
      "detr=10 intended=0 moderate -> redraw class")
check(f(4, 14)[0].startswith("people_count:"),
      "detr=14 intended=4 beyond +2 -> redraw class")
check(f(2, 4) == [] and f(1, 3) == [] and f(0, 0) == [],
      "intended>0 +2 slack kept")
check(f(2, 0)[0].startswith("people_missing"),
      "detr=0 intended=2 missing flagged")
check(f(0, None) == [] and f(3, None) == [],
      "detr unavailable -> no count fail")

# integration: suspect count -> needs_review, no auto redraw
job = app.FusionJob("v56detr", tempfile.mkdtemp(),
                    plan_enabled=False)
_buf = io.BytesIO()
_Im.new("RGB", (320, 240), (160, 155, 145)).save(_buf, "JPEG")
job.prepare(_buf.getvalue())
app.DETR_FN = lambda img: 32
try:
    job._run_slot(1)  # fallback slot2 intended 0
finally:
    app.DETR_FN = None
_s = job.meta["slots"][1]
check(any(x.startswith("people_count_suspect")
          for x in _s.get("gate_fails") or []),
      f"suspect recorded {_s.get('gate_fails')}")
check(_s["status"] == "needs_review"
      and not _s.get("auto_redraw"),
      "suspect needs_review, no redraw triggered")

# --- 3 blue_hour semantics aligned ---
check("DUSK, not full night" in app._WEATHER_SPEC["blue_hour"],
      "blue_hour spec: dusk not full night")
check("dusk targets (golden/blue_hour) are NOT night"
      in app._REVIEW_PROMPT
      and "crushed to full-night black" in app._REVIEW_PROMPT,
      "review: dusk passes identity, full-night crush fails")
for bw in ("clear_morning", "midday", "overcast"):
    ws = app._assign_weathers("outdoor", bw)
    check(all(app._WEATHER_LIGHT_CLASS[w] != "night"
              for w in ws),
          f"day base {bw} no night slot {ws}")

ver = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.58", f"VERSION {ver}")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
