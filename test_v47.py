import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app

# .47 / QA181: daylight override tiers, boats in all outdoor
# scenes, traffic keyword scans every ASCII hit.
assert open("VERSION").read().strip() == "2026.12.27.47"

ok = app._traffic_keyword_ok
assert ok({"scene": "canal, no car here but a car lane"}) is True
assert ok({"scene": "canal", "elements": ["no cars"]}) is False
assert ok({"scene": "canal", "elements": ["scarf", "carpet"]}) is False
assert ok({"scene": "运河", "elements": ["无车辆"]}) is False

def locks(env, base, wid, **kw):
    job = app.FusionJob.__new__(app.FusionJob)
    job._plan = {"env": env, "base_weather": base,
                 "weathers": [wid] * 5, **kw}
    return job._weather_camera_locks(0)

# full override only for true day weathers, outdoor night base
assert "DAYLIGHT OVERRIDE" in locks("outdoor", "night", "midday")
assert "DAYLIGHT OVERRIDE" not in locks("outdoor", "night", "golden")
assert "ANTI-NIGHT" in locks("outdoor", "night", "golden")
assert "ANTI-NIGHT" in locks("outdoor", "night", "fog")
assert "OVERRIDE" not in locks("outdoor", "night", "night")
assert "ANTI-NIGHT" not in locks("outdoor", "night", "blue_hour")
assert "OVERRIDE" not in locks("indoor", "night", "warm_lamp")
assert "OVERRIDE" not in locks("outdoor", "midday", "overcast")

# boats movable with and without road, never indoor
assert "boats/ships are movable" in locks(
    "outdoor", "midday", "fog", has_road=True)
assert "boats/ships are movable" in locks(
    "outdoor", "midday", "fog", has_road=False,
    has_vehicles=False)
assert "boats/ships" not in locks("indoor", "midday", "warm_lamp")
print("test_v47 PASS")
