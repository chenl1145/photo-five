import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app
import error_rules
from PIL import Image

# .43 / QA180: traffic keyword fallback negation guard,
# remove_ok not scanned, review anchors, oil-smear low-light.
assert open("VERSION").read().strip() == "2026.12.27.43"

ok = app._traffic_keyword_ok
assert ok({"scene": "石阶天梯", "elements": ["无车辆", "无道路"]}) is False
assert ok({"scene": "运河", "elements": ["没有汽车"]}) is False
assert ok({"scene": "运河", "remove_ok": ["汽车", "车辆"]}) is False
assert ok({"scene": "夜市街道", "elements": ["霓虹招牌"]}) is True
assert ok({"scene": "路口", "elements": ["无车辆", "交通灯"]}) is True
assert ok({"scene": "canal", "elements": ["no cars"]}) is False
assert ok({"scene": "street corner", "elements": []}) is True

# review prompt carries the two anchors generation got in .42
assert "12% of frame" in app._REVIEW_PROMPT
assert "invented beach" in app._REVIEW_PROMPT

# oil-smear: textured base vs smooth result fires in daylight,
# stays silent in low-light weathers
base = Image.new("RGB", (256, 256))
px = base.load()
for y in range(256):
    for x in range(256):
        v = 200 if (x // 4 + y // 4) % 2 else 60
        px[x, y] = (v, v, v)
smooth = Image.new("RGB", (256, 256), (130, 130, 130))
day = error_rules.gate_slot(smooth, base=base, mode="merged",
                            weather="clear_morning")
assert "vegetation_oil_smear" in day, day
for w in ("night", "fog", "blue_hour", "dim_closing",
          "night_lamp", "warm_lamp"):
    f = error_rules.gate_slot(smooth, base=base, mode="merged",
                              weather=w)
    assert "vegetation_oil_smear" not in f, (w, f)
print("test_v43 PASS")
