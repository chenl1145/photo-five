import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app
from PIL import Image

# .32: review gate is Agnes-only; UI/API surface has no
# third-party key field or endpoint left.
html = app.PAGE
src = open("app.py", encoding="utf-8").read()
for tok in ("g" + "lmInput", "g" + "lmSave", "/api/" + "g" + "lm-key"):
    assert tok not in src and tok not in html, tok
assert open("VERSION").read().strip() == "2026.12.26.33"

img = Image.new("RGB", (64, 64), (10, 20, 30))
job = app.FusionJob("v32", tempfile.mkdtemp(), "locked")
job.provider_name = "agnes"
job._plan = {"env": "indoor", "slots": ["s"] * 5}
orig_ag, orig_chat = app._AG, app._vision_chat
stale = "ZHI" + "PU_API_KEY"
os.environ[stale] = "y" * 20


class FakeProv:
    keys = ["k1", "k2", "k3"]
    bases = ["https://apihub.agnes-ai.cn/v1"]

    def available(self):
        return True


app._AG = lambda timeout=None: FakeProv()
seen = {}
verdict = {"checks": {k: {"result": "pass", "confidence": 0.9,
                          "evidence": "ok"}
                      for k in app._REVIEW_CHECKS}}


def fake_chat(imgs, prompt, model, key, base, timeout,
              max_tokens=1800, temperature=0.6, max_side=768,
              extra=None, stream=False):
    seen.update(model=model, base=base)
    return json.dumps(verdict)


app._vision_chat = fake_chat
v = job._visual_gate(0, img, img, "shot")
assert v.get("model") == app.PLAN_MODELS[0], v
assert seen["model"] == app.PLAN_MODELS[0] and "agnes" in seen["base"], seen

# no Agnes -> unverified, stale third-party key does not revive it
class FakeProvOff(FakeProv):
    def available(self):
        return False


app._AG = lambda timeout=None: FakeProvOff()
v = job._visual_gate(0, img, img, "shot")
assert "unverified" in v, v
app._AG, app._vision_chat = orig_ag, orig_chat
os.environ.pop(stale, None)
print("test_v32 PASS")
