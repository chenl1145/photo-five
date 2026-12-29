#!/usr/bin/env python3
""".49 phone-snapshot finish (owner 2026-12-29 seq1911/1912,
Cue/Pickle seq1913/1914 fused): scene-adaptive phone-ISP
prompt wording + deterministic light post pipeline (micro
luma noise, one JPEG q89 4:2:0 encode, source icc/exif/
comment preserved, env kill switch = true legacy rollback).
A/B on one synthetic image, pipeline on vs off."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
os.environ["PHOTO_FIVE_REVIEW"] = "off"
import app  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from PIL.JpegImagePlugin import get_sampling  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


# --- prompt: phone-ISP wording, scene-adaptive lens ---
check("NOT AI ART" in app._ANTI_AI and "plastic" in app._ANTI_AI,
      "anti-ai block kept (v36 contract)")
check("deep depth of field" in app._ANTI_AI
      and "creamy bokeh" in app._ANTI_AI
      and "HDR candy" in app._ANTI_AI
      and "sensor noise" in app._ANTI_AI
      and "skin smoothing" in app._ANTI_AI
      and "cinematic" in app._ANTI_AI,
      "phone-ISP wording: deep DOF/exposure/no-HDR/no-smoothing")
check("24mm" not in app._ANTI_AI and "26mm" not in app._ANTI_AI
      and "24-26" not in app._ANTI_AI,
      "no hard-coded focal length")
_in = app._anti_ai_for("indoor")
_out = app._anti_ai_for("outdoor")
check("NO wide-angle distortion" in _in
      and "slight wide-angle feel" not in _in,
      "indoor lens wording: no wide distortion")
check("slight wide-angle feel" in _out
      and "NO wide-angle distortion" not in _out,
      "outdoor lens wording: slight wide ok")
check(app._anti_ai_for("semi") == _out
      and app._anti_ai_for(None) == app._ANTI_AI
      and app._anti_ai_for("bogus") == app._ANTI_AI,
      "semi=outdoor, unknown env=neutral block")
check(app._anti_ai_for(" Indoor ") == _in
      and app._anti_ai_for("OUTDOOR") == _out
      and app._anti_ai_for(" Semi\n") == _out
      and app._anti_ai_for(123) == app._ANTI_AI,
      "env normalized strip/lower, non-str=neutral")
check("natural phone lens perspective matching the scene"
      in app._ANTI_AI
      and "indoor" not in app._ANTI_AI
      and "outdoors" not in app._ANTI_AI
      and "wide-angle" not in app._ANTI_AI,
      "unknown-env lens wording neutral (no scene bias)")
check("bypass" not in app._ANTI_AI.lower()
      and "detector" not in app._ANTI_AI.lower()
      and "undetectable" not in app._ANTI_AI.lower(),
      "no detector-bypass wording")

# --- synthetic image A/B: pipeline on vs off ---
img = Image.new("RGB", (512, 384))
d = ImageDraw.Draw(img)
for y in range(384):
    d.line([(0, y), (512, y)],
           fill=(40 + y // 3, 90 + y // 4, 160 - y // 5))
d.ellipse([120, 60, 300, 240], fill=(210, 170, 120))
d.rectangle([330, 200, 480, 340], fill=(70, 120, 80))
d.rectangle([30, 280, 200, 360], fill=(200, 200, 205))

tmp = tempfile.mkdtemp()
p_on = os.path.join(tmp, "on.jpg")
p_off = os.path.join(tmp, "off.jpg")

os.environ.pop("PHOTO_FIVE_PHONE_FINISH", None)
check(app._phone_finish_enabled(), "pipeline default on")
app._save_slot_image(img, p_on)

os.environ["PHOTO_FIVE_PHONE_FINISH"] = "off"
check(not app._phone_finish_enabled(), "env kill switch off")
app._save_slot_image(img, p_off)
os.environ.pop("PHOTO_FIVE_PHONE_FINISH", None)
check(app._phone_finish_enabled(), "switch back on after unset")

with Image.open(p_on) as a, Image.open(p_off) as b:
    a.load()
    b.load()
    check(a.size == img.size == b.size, "size unchanged on/off")
    check(a.format == "JPEG" and b.format == "JPEG",
          "both decode as JPEG")
    check(get_sampling(a) == 2,
          f"pipeline JPEG is 4:2:0 (sampling={get_sampling(a)})")
    check(len(a.getexif()) == 0, "pipeline JPEG has no exif tags")
    ab = a.convert("RGB").tobytes()
    bb = b.convert("RGB").tobytes()
mean_abs = sum(abs(x - y) for x, y in zip(ab, bb)) / len(ab)
check(0 < mean_abs <= 3.0,
      f"on/off pixel mean-abs-diff in (0, 3.0]: {mean_abs:.3f}")
raw_on = open(p_on, "rb").read()
check(b"Exif" not in raw_on, "no Exif segment bytes in pipeline JPEG")
check(0 < os.path.getsize(p_on) < 512 * 384,
      "pipeline file sane size")

# --- determinism + source metadata preserved, none invented ---
f1 = app._phone_finish(img).tobytes()
f2 = app._phone_finish(img).tobytes()
check(f1 == f2, "phone finish deterministic for same input")
src = img.copy()
_icc = b"fake-icc-profile-bytes-for-passthrough-test"
_exif = Image.Exif()
_exif[271] = "TestMake"  # Make tag
src.info["icc_profile"] = _icc
src.info["exif"] = _exif.tobytes()
src.info["comment"] = b"source-comment-keep-me"
src.info["dpi"] = (300, 300)
for _mode in ("on", "off"):
    if _mode == "off":
        os.environ["PHOTO_FIVE_PHONE_FINISH"] = "off"
    p_meta = os.path.join(tmp, f"meta_{_mode}.jpg")
    app._save_slot_image(src, p_meta)
    with Image.open(p_meta) as m:
        m.load()
        if _mode == "on":
            check(m.info.get("icc_profile") == _icc,
                  "on: icc_profile passed through")
            check(m.getexif().get(271) == "TestMake",
                  "on: exif passed through")
            check(m.info.get("dpi") == (300, 300),
                  "on: dpi passed through")
        check(m.info.get("comment") == b"source-comment-keep-me",
              f"{_mode}: comment passed through")
    # off is the exact legacy save: source info never cleared
    check(src.info.get("icc_profile") == _icc
          and src.info.get("comment") == b"source-comment-keep-me",
          f"{_mode}: source info not cleared")
os.environ.pop("PHOTO_FIVE_PHONE_FINISH", None)

# --- version ---
ver = open(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "VERSION")).read().strip()
check(ver == "2026.12.29.56", f"VERSION bumped: {ver}")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
