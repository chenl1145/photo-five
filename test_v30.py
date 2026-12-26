import inspect, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app

# .32: third-party judge fully removed (owner 2026-12-26).
# Banned tokens built dynamically so this file stays clean too.
BANNED = ["g" + "lm", "zhi" + "pu", "智" + "谱", "big" + "model"]
for name in ("app.py", "README.md"):
    src = open(name, encoding="utf-8").read().lower()
    for tok in BANNED:
        assert tok not in src, (name, tok)
_g = "G" + "LM"
for attr in (_g + "_BASE", _g + "_MODEL", _g + "_STAGGER_S",
             "_" + _g.lower() + "_key", "_" + _g.lower() + "_extra",
             "_plan_budget_s", "_save_env_var"):
    assert not hasattr(app, attr), attr
# .33: extra is back as the generic Agnes thinking switch only
assert "extra" in inspect.signature(app._vision_chat).parameters
assert "stream" in inspect.signature(app._vision_chat).parameters

# planner is Agnes-only: no Agnes -> None even if a stale
# third-party key env var is still set in the environment
from PIL import Image
img = Image.new("RGB", (64, 64), (10, 20, 30))
orig_call, orig_ag = app._plan_call, app._AG
stale = "ZHI" + "PU_API_KEY"
os.environ[stale] = "y" * 20


class FakeProv:
    keys = ["k"]
    bases = ["https://apihub.agnes-ai.cn/v1"]

    def available(self):
        return False


app._AG = lambda timeout=None: FakeProv()
assert app._plan_scene(img, timeout=5) is None


# planner: Agnes primary wins, only Agnes models/bases called
class FakeProv2(FakeProv):
    def available(self):
        return True


app._AG = lambda timeout=None: FakeProv2()
calls = []


def fake_call(im, model, key, base, timeout, extra=None):
    calls.append((model, base))
    return {"env": "indoor", "scene": "s", "light": "l",
            "elements": [], "stand_zones": [], "forbid_zones": [],
            "placements": [], "add_ok": [], "remove_ok": [],
            "forbid": [], "slots": ["a"] * 5, "model": model}


app._plan_call = fake_call
plan = app._plan_scene(img, timeout=5)
assert plan and plan["model"] == app.PLAN_MODELS[0], plan
assert calls and all(m in app.PLAN_MODELS for m, _ in calls), calls
assert all("agnes" in b for _, b in calls), calls
app._plan_call, app._AG = orig_call, orig_ag
os.environ.pop(stale, None)
print("test_v30 PASS")
