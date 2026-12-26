import inspect, io, json, os, sys, tempfile, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app
import providers
from PIL import Image

# .33 free-strongest judge combo constants
assert app.PLAN_WAIT_S == 22 and app.PLAN_THINK_SOFT_S == 20
assert app.REVIEW_WAIT_S == 22 and app.REVIEW_THINK_SOFT_S == 16
assert app.JUDGE_MAX_SIDE == 1280 and app.JUDGE_MAX_TOKENS == 8192
assert app.JUDGE_THINK_EXTRA == {
    "thinking": {"type": "enabled", "budget_tokens": 2048}}
assert app._judge_extra("agnes-3.0-flash") == app.JUDGE_THINK_EXTRA
assert app._judge_extra("agnes-2.5-flash") is None  # backup, no extra
sig = inspect.signature(app._vision_chat).parameters
assert "extra" in sig and "stream" in sig

img = Image.new("RGB", (64, 64), (10, 20, 30))

# --- SSE parsing: content concatenated, reasoning ignored,
# extra merged, core fields win over extra hijack attempt
captured = {}


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def fake_urlopen(req, timeout):
    captured["payload"] = json.loads(req.data.decode())
    lines = [
        'data: {"choices":[{"delta":{"reasoning_content":"secret think"}}]}',
        'data: {"choices":[{"delta":{"content":"{\\"env\\":"}}]}',
        'data: {"choices":[{"delta":{"content":"\\"indoor\\"}"}}]}',
        "data: [DONE]",
    ]
    return FakeResp(("\n".join(lines) + "\n").encode())


orig = providers._urlopen
providers._urlopen = fake_urlopen
try:
    txt = app._vision_chat(
        [img], "p", "agnes-3.0-flash", "k",
        "https://apihub.agnes-ai.cn/v1", 5,
        max_tokens=8192, temperature=0.2, max_side=1280,
        extra=dict(app.JUDGE_THINK_EXTRA, model="hijack"),
        stream=True)
finally:
    providers._urlopen = orig
assert txt == '{"env":"indoor"}', txt
pl = captured["payload"]
assert pl["model"] == "agnes-3.0-flash" and pl["stream"] is True
assert pl["thinking"] == {"type": "enabled", "budget_tokens": 2048}
assert pl["max_tokens"] == 8192 and pl["temperature"] == 0.2

# plain-JSON fallback when endpoint ignores stream=true
providers._urlopen = lambda req, timeout: FakeResp(json.dumps(
    {"choices": [{"message": {"content": "plain"}}]}).encode())
try:
    assert app._vision_chat([img], "p", "m", "k", "https://x/v1",
                            5, stream=True) == "plain"
finally:
    providers._urlopen = orig


# --- _race_judge decision rules (scaled-down clocks)
def route(fn, prio, delay=0.0, label=""):
    return {"fn": fn, "prio": prio, "delay": delay, "label": label}


def sleeper(dt, val):
    def _f():
        time.sleep(dt)
        return val
    return _f


def failer(dt=0.0):
    def _f():
        time.sleep(dt)
        raise ValueError("boom")
    return _f


# thinking within soft wins over earlier fast
t0 = time.monotonic()
r, label = app._race_judge(
    [route(sleeper(0.35, "think"), 0, label="thinking"),
     route(sleeper(0.05, "fast"), 1, label="fast")],
    max_wait=2.0, soft_wait=0.8)
assert (r, label) == ("think", "thinking"), (r, label)
assert time.monotonic() - t0 < 0.7

# fast held only to soft deadline, then used (thinking too slow)
t0 = time.monotonic()
r, label = app._race_judge(
    [route(sleeper(1.5, "think"), 0, label="thinking"),
     route(sleeper(0.05, "fast"), 1, label="fast")],
    max_wait=2.0, soft_wait=0.4)
dt = time.monotonic() - t0
assert (r, label) == ("fast", "fast") and 0.35 <= dt < 0.9, dt

# thinking error -> held fast used immediately, no soft wait
t0 = time.monotonic()
r, label = app._race_judge(
    [route(failer(0.15), 0, label="thinking"),
     route(sleeper(0.05, "fast"), 1, label="fast")],
    max_wait=2.0, soft_wait=1.5)
assert (r, label) == ("fast", "fast")
assert time.monotonic() - t0 < 0.6

# backup fires early only when both primaries errored
t0 = time.monotonic()
r, label = app._race_judge(
    [route(failer(0.05), 0, label="thinking"),
     route(failer(0.05), 1, label="fast"),
     route(sleeper(0.05, "bk"), 2, delay=5.0, label="backup")],
    max_wait=3.0, soft_wait=1.0)
assert (r, label) == ("bk", "backup")
assert time.monotonic() - t0 < 1.0

# backup never fires when a valid result is held
fired = []
r, label = app._race_judge(
    [route(sleeper(0.2, "think"), 0, label="thinking"),
     route(sleeper(0.02, "fast"), 1, label="fast"),
     route(lambda: fired.append(1) or "bk", 2, delay=0.05,
           label="backup")],
    max_wait=2.0, soft_wait=0.8)
assert label == "thinking" and not fired

# all fail -> raises; cancel -> prompt TimeoutError
try:
    app._race_judge([route(failer(), 0), route(failer(), 1)],
                    max_wait=2.0, soft_wait=1.0)
    raise AssertionError("should raise")
except ValueError:
    pass
cancel = threading.Event()
threading.Timer(0.1, cancel.set).start()
t0 = time.monotonic()
try:
    app._race_judge([route(sleeper(2, "x"), 0),
                     route(sleeper(2, "y"), 1)],
                    max_wait=3.0, soft_wait=2.0,
                    cancel_event=cancel)
    raise AssertionError("should cancel")
except TimeoutError:
    assert time.monotonic() - t0 < 0.8

# --- planner wiring: t0 dual, different keys, extra only on
# thinking route, judge label recorded
class FakeProv:
    keys = ["k1", "k2", "k3"]
    bases = ["https://apihub.agnes-ai.com/v1",
             "https://apihub.agnes-ai.cn/v1"]

    def available(self):
        return True


orig_ag, orig_call = app._AG, app._plan_call
app._AG = lambda timeout=None: FakeProv()
calls = []
lock = threading.Lock()


def fake_call(im, model, key, base, timeout, extra=None):
    with lock:
        calls.append((model, key, base, extra))
    return {"env": "indoor", "scene": "s", "light": "l",
            "elements": [], "stand_zones": [], "forbid_zones": [],
            "placements": [], "add_ok": [], "remove_ok": [],
            "forbid": [], "slots": ["a"] * 5, "model": model}


app._plan_call = fake_call
plan = app._plan_scene(img, timeout=5)
app._AG, app._plan_call = orig_ag, orig_call
assert plan and plan["judge"] == "thinking", plan
think_calls = [c for c in calls if c[3]]
fast_calls = [c for c in calls if not c[3]]
assert think_calls and think_calls[0][1] == "k1", calls
assert think_calls[0][3] == app.JUDGE_THINK_EXTRA, calls
assert all(c[2].endswith(".cn/v1") for c in calls), calls
assert all(c[1] != "k1" for c in fast_calls), calls

# --- review wiring: dual, temp 0, 1280, stream, judge label
job = app.FusionJob("v33", tempfile.mkdtemp(), "locked")
job.provider_name = "agnes"
job._plan = {"env": "indoor", "slots": ["s"] * 5}
orig_chat = app._vision_chat
seen = []
verdict = {"checks": {k: {"result": "pass", "confidence": 0.9,
                          "evidence": "ok"}
                      for k in app._REVIEW_CHECKS}}


def fake_chat(imgs, prompt, model, key, base, timeout,
              max_tokens=1800, temperature=0.6, max_side=768,
              extra=None, stream=False):
    with lock:
        seen.append(dict(model=model, key=key, temp=temperature,
                         side=max_side, tokens=max_tokens,
                         extra=extra, stream=stream, n=len(imgs)))
    return json.dumps(verdict)


app._AG = lambda timeout=None: FakeProv()
app._vision_chat = fake_chat
v = job._visual_gate(0, img, img, "shot")
app._AG, app._vision_chat = orig_ag, orig_chat
assert v.get("judge") == "thinking", v
assert seen and all(x["temp"] == 0 and x["side"] == 1280
                    and x["tokens"] == 8192 and x["stream"]
                    and x["n"] == 2 for x in seen), seen
assert any(x["extra"] == app.JUDGE_THINK_EXTRA for x in seen), seen
assert len({x["key"] for x in seen}) >= 2, seen  # different keys

print("test_v33 PASS")
