#!/usr/bin/env python3
"""seq1451-1457 carousel regression: moderate composition band
calibrated on old five sets, low-res fallback, Agnes 429 backoff
retry, gate metrics/status persisted (no snapshot race), item-only
prompt deconflict. Run: .venv/bin/python test_seq1457.py"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image  # noqa: E402
import app  # noqa: E402
import error_rules  # noqa: E402
import fusion_v3 as v3  # noqa: E402
import shots_v4 as v4  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


def metrics_of(base_p, slot_p):
    base = Image.open(base_p).convert("RGB")
    img = Image.open(slot_p).convert("RGB")
    return error_rules.composition_metrics(img, base)


# --- carousel: moderate band catches 1/2/4, slot3 clean, slot5
# low_match + low_res_fallback; metrics always present ---
car = os.path.join(HERE, "jobs/0e7589861e31")
if os.path.exists(os.path.join(car, "orig.png")):
    base = Image.open(os.path.join(car, "orig.png")).convert("RGB")
    for i in (1, 2, 4):
        f, m = metrics_of(os.path.join(car, "orig.png"),
                          os.path.join(car, f"slot{i}.jpg"))
        check(any(x.startswith("viewpoint_moderate_drift") for x in f),
              f"carousel slot{i} moderate drift flagged {f}")
        check(all(k in m for k in ("scale", "center_disp", "tx_W",
                                   "ty_H", "good", "base_features")),
              f"carousel slot{i} metrics persisted {m}")
    f3, m3 = metrics_of(os.path.join(car, "orig.png"),
                        os.path.join(car, "slot3.jpg"))
    check(f3 == [] and m3["status"] == "pass" and "scale" in m3,
          f"carousel slot3 pass with metrics {f3} {m3.get('scale')}")
    img5 = Image.open(os.path.join(car, "slot5.jpg")).convert("RGB")
    g5 = error_rules.gate_slot(img5, base)
    check(any(x.startswith("low_res_fallback") for x in g5),
          f"carousel slot5 low_res_fallback {g5}")
    check(any("low_match" in x for x in g5),
          f"carousel slot5 low_match also recorded {g5}")
else:
    check(False, "carousel job fixture missing jobs/0e7589861e31")

# --- old five sets: moderate band must not false-fire on the
# accepted slots (scale overlap is why combo, not 0.90 cut) ---
OLD = [
    ("spring-e2e", "test-output/spring-e2e-app-20261225/orig.png",
     "test-output/spring-e2e-app-20261225", (2, 3, 5)),
    ("spring-obvious", "inputs/base-20261225-1358-spring.jpg",
     "test-output/spring-20261225", (1, 4, 5)),
    ("dragon", "test-output/dragon-20261225/orig.png",
     "test-output/dragon-20261225", (1, 2, 3, 5)),
    ("locked-weather", "test-output/cloudflare/clean_base.png",
     "test-output/locked-weather", (1, 2, 3, 4, 5)),
    ("locked-v2", "test-output/cloudflare/clean_base.png",
     "test-output/locked-v2", (1, 2, 3, 4, 5)),
]
for name, bp, d, slots in OLD:
    bp, d = os.path.join(HERE, bp), os.path.join(HERE, d)
    if not os.path.exists(bp):
        print(f"SKIP {name} base absent")
        continue
    for i in slots:
        f, m = metrics_of(bp, os.path.join(d, f"slot{i}.jpg"))
        check(not any(x.startswith("viewpoint_moderate_drift")
                      for x in f),
              f"{name} slot{i} no moderate false-fire "
              f"scale={m.get('scale')} disp={m.get('center_disp')} "
              f"good={m.get('good')}")

# --- low-res synthetic: smaller than base flags, same size not ---
b = Image.new("RGB", (400, 500), (90, 100, 110))
check(any(x.startswith("low_res_fallback") for x in
          error_rules.gate_slot(Image.new("RGB", (368, 480)), b)),
      "synthetic low-res flagged")
check(not any(x.startswith("low_res_fallback") for x in
              error_rules.gate_slot(Image.new("RGB", (400, 500)), b)),
      "synthetic same-size not low-res")

# --- Agnes 429: one backoff retry before fallback; gates_status
# + meta.json persisted with composition metrics ---
app.AGNES_429_BACKOFF_S = 0
# .38: isolate 429 retry from live visual review
os.environ["PHOTO_FIVE_REVIEW"] = "off"
d = tempfile.mkdtemp(prefix="pf-seq1457-")
job = app.FusionJob("seq1457", d, "locked", gates_enabled=True)
job.base = Image.open(os.path.join(car, "orig.png")).convert("RGB")
calls = {"n": 0}


def flaky(name, shot, slot=0, **k):
    calls["n"] += 1
    if name == "agnes" and calls["n"] == 1:
        err = Exception("Agnes HTTP 429: rate limited")
        err.status = 429
        raise err
    return Image.new("RGB", job.base.size, (235, 225, 200))


job._provider_edit = flaky
check(job._run_slot(0), "429 slot ran")
s1 = job.meta["slots"][0]
check(calls["n"] == 2 and s1["provider"] == "agnes"
      and "429" in s1.get("retry_note", ""),
      f"agnes 429 retried once, no fallback {calls} {s1.get('retry_note')}")
check("composition" in s1 and "gate_fails" in s1
      and s1.get("output_size") == list(job.base.size),
      f"slot gate+composition+output_size recorded {s1.get('composition')}")
job._apply_gates()  # incomplete five: must NOT claim complete
check(job.meta["gates_status"] == "pending",
      f"incomplete five gates_status pending, not complete "
      f"({job.meta['gates_status']})")
check(os.path.exists(os.path.join(d, "meta.json")),
      "meta.json persisted in job dir")
disk = json.load(open(os.path.join(d, "meta.json")))
check(disk["gates_status"] == "pending"
      and "composition" in disk["slots"][0],
      "disk meta carries gates_status + composition metrics")
check(job.meta.get("cv2_available") is True,
      "cv2_available recorded true under venv")

# --- item-only prompt deconflict (both modes) ---
for mode, prompts in (("locked", [v3.KEEP + t for _, t in v3.SHOTS]),
                      ("multi", [v4.COMMON + t for _, t in v4.SHOTS])):
    check(all("hanging from" in p and "invent foreground ground" in p
              for p in prompts),
          f"{mode}: hang/lean + never invent foreground ground")
for idx in (1, 3):
    t = v3.SHOTS[idx][1]
    check("hanging" in t and "never zoom out" in t
          and "full base flat on the wide flat ground" not in t
          and "full base flat on the wet flat ground" not in t,
          f"locked item shot{idx + 1} deconflicted")

print("RESULT", "FAIL " + str(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
