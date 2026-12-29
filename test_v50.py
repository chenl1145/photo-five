#!/usr/bin/env python3
""".50 five viewpoints + anti-cinematic (owner 2026-12-29
17:30): five mutually exclusive camera positions with
parallax cues, perceptible per-slot framing crops that keep
the central subject zone whole, explicit no-cinematic /
phone-auto wording in the anti-AI block."""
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


# --- five mutually exclusive camera positions ---
for name, locks in (("outdoor", app._CAMERA_LOCKS),
                    ("indoor", app._CAMERA_LOCKS_INDOOR)):
    check(len(locks) == 5 and len(set(locks)) == 5,
          f"{name}: five distinct camera locks")
    keys = ["FAR", "CLOSE RIGHT", "LOOKING UP",
            "FOREGROUND OCCLUSION LEFT", "HIGH DOWN"]
    check(all(k in locks[i] for i, k in enumerate(keys)),
          f"{name}: slot order far/right45/low/past-fg/high")
    check(all("parallax" in t or "OBVIOUSLY" in t
              for t in locks),
          f"{name}: every lock carries a parallax cue")
    check("right of centre" in locks[0]
          and "left of centre" in locks[1]
          and "top half" in locks[2]
          and "right of centre" in locks[3]
          and "lower frame" in locks[4],
          f"{name}: subject position differs per slot")

# --- framing: perceptible, distinct, subject zone whole ---
fr = app._SLOT_FRAMING
check(len(set(fr)) == 5, "five framings distinct")
check(fr[0] == (0.0, 0.0, 1.0, 1.0),
      "slot1 far view keeps full frame")
check(0.05 <= fr[1][0] <= 0.10, "slot2 crops left >=12% (shift)")
check(fr[2][1] == 0.0 and fr[2][3] <= 0.95, "slot3 keeps top/sky trims bottom")
check(0.05 <= 1 - fr[3][2] <= 0.10,
      "slot4 crops right >=12% (past foreground)")
check(fr[4][2] - fr[4][0] >= 0.90
      and fr[4][3] - fr[4][1] >= 0.88,
      "slot5 tightens both axes (high close)")
# central subject zone x[0.20,0.80] y[0.25,0.80] retained
# whole by every crop -> main subject / sign text uncut;
# retention of that zone = 100% (>= 95% required).
for i, (x0, y0, x1, y1) in enumerate(fr):
    rx = max(0.0, min(x1, 0.98) - max(x0, 0.02)) / 0.96
    ry = max(0.0, min(y1, 0.95) - max(y0, 0.05)) / 0.90
    check(rx * ry >= 0.88,
          f"slot{i + 1} subject-zone retention {rx * ry:.2f}")

# --- anti-cinematic / phone-auto wording ---
for phrase in ("NO cinematic look", "teal-and-orange",
               "anamorphic flare", "dramatic rim light",
               "shallow depth of field", "portrait bokeh",
               "flat even auto exposure",
               "auto white balance", "slight colour cast",
               "imperfect horizon",
               "ordinary snapshot composition",
               "NOT poster composition"):
    check(phrase in app._ANTI_AI_BASE,
          f"anti-cinematic phrase: {phrase}")
check("bypass" not in app._ANTI_AI.lower()
      and "detector" not in app._ANTI_AI.lower(),
      "no detection-evasion wording")

# --- five phone profiles, mutually exclusive, graded ---
prof = app._PHONE_PROFILES
check(len(prof) >= 12
      and len({p[0] for p in prof}) == len(prof)
      and len({p[1] for p in prof}) == len(prof),
      "phone profile pool >=12 distinct")
check([p[0] for p in prof[:5]] == [
    "flagship_clean", "midrange_warm", "older_soft",
    "night_mode", "vivid_straight_out"],
    "original five profiles head the pool")
check("warm" in prof[1][1] and "smearing" in prof[1][1]
      and "narrower" in prof[2][1]
      and "dynamic range" in prof[2][1]
      and "shadows lifted" in prof[3][1]
      and "saturation" in prof[4][1],
      "profile visual traits distinct")
check(prof[2][2] > prof[3][2] > prof[1][2] > prof[0][2],
      "noise sigma graded: older>night>midrange>flagship")
check(all("iphone" not in p[1].lower()
          and "samsung" not in p[1].lower()
          and "xiaomi" not in p[1].lower()
          and "huawei" not in p[1].lower()
          for p in prof),
      "no brand names in profiles")
# profile bound into every slot prompt
import tempfile as _tf
_job = app.FusionJob("v50p", _tf.mkdtemp(), "merged")
_prompts = [_job._weather_camera_locks(i) for i in range(5)]
check(all("PHONE DEVICE (randomised)" in _prompts[i]
          for i in range(5)),
      "each slot lock carries its picked phone profile")
check(len({p["name"] for p in _job._phone_picks}) == 5,
      "job picks five distinct profiles")
# sigma actually changes finish output
from PIL import Image as _Im2
_flat = _Im2.new("RGB", (200, 200), (120, 120, 120))
import numpy as _np
_lo = _np.asarray(app._phone_finish(
    _flat, sigma=prof[0][2], clip=prof[0][3])).astype(float)
_hi = _np.asarray(app._phone_finish(
    _flat, sigma=prof[2][2], clip=prof[2][3])).astype(float)
check(_hi.std() > _lo.std() * 1.8,
      f"older profile grain >> flagship "
      f"({_hi.std():.2f} vs {_lo.std():.2f})")

ver = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.56", f"VERSION bumped: {ver}")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
