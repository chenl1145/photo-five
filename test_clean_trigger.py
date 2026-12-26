#!/usr/bin/env python3
"""seq1519/1520: clean_base trigger = face OR human-seg area.
Back-view people (no frontal face) must trigger; empty/still-life
must not; seg-unavailable / clean-failure must flag needs_review."""
import io, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image
import app

fails = []
def check(c, l):
    print(("PASS " if c else "FAIL ") + l)
    if not c:
        fails.append(l)

CALLS = []
class FakeAG:
    def __init__(self, timeout=None):
        pass
    def edit(self, img, prompt, slot=0):
        CALLS.append(prompt)
        return Image.new("RGB", img.size, (200, 200, 200))
class BoomAG:
    def __init__(self, timeout=None):
        pass
    def edit(self, img, prompt, slot=0):
        raise RuntimeError("provider down")

def make_job(seg, faces=0, ag=FakeAG, resid=0.0, detr=3):
    calls = {"n": 0}
    def seg_fn(img):
        calls["n"] += 1
        return seg if calls["n"] == 1 else resid
    app.HUMAN_SEG_FN = seg_fn
    _dcalls = {"n": 0}
    def detr_fn(img):
        _dcalls["n"] += 1
        if _dcalls["n"] == 1:
            return detr
        # post-clean resid DETR (.15): mirror resid intent
        return None if resid is None else (0 if resid == 0 else 1)
    app.DETR_FN = detr_fn
    app._detect_faces = lambda img: [(0, 0, 10, 10)] * faces
    app._AG = ag
    CALLS.clear()
    job = app.FusionJob("t", tempfile.mkdtemp(), "locked")
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (120, 130, 140)).save(buf, "PNG")
    job.prepare(buf.getvalue())
    job._clean_original_people()
    return job

# back-view: no face, seg 3% -> triggers clean
j = make_job(0.03, faces=0)
check(len(CALLS) == 1 and j.meta["clean_base_needs_review"] is False
      and "cleared first" in j.meta["clean_base"],
      f"back-view seg triggers clean {j.meta.get('clean_base')}")
# frontal face, seg tiny -> still triggers (double insurance)
j = make_job(0.001, faces=1)
check(len(CALLS) == 1, "frontal face triggers clean")
# empty scene: no face, seg 0, DETR 0 -> no call, no review flag
j = make_job(0.0, faces=0, detr=0)
check(len(CALLS) == 0 and j.meta["clean_base_needs_review"] is False,
      f"empty scene skips clean {j.meta.get('clean_base')}")
# still-life small false positive 0.2% + DETR 0 -> no call
j = make_job(0.002, faces=0, detr=0)
check(len(CALLS) == 0, "still-life 0.2% seg + DETR 0 skips clean")
# seg unavailable, no face -> explicit needs_review, not silent pass
j = make_job(None, faces=0, detr=None)
check(len(CALLS) == 0 and j.meta["clean_base_needs_review"] is True,
      f"seg unavailable flags review {j.meta.get('clean_base')}")
# clean edit fails -> explicit needs_review
j = make_job(0.03, faces=0, ag=BoomAG)
check(j.meta["clean_base_needs_review"] is True
      and "needs review" in j.meta["clean_base"],
      f"clean failure flags review {j.meta.get('clean_base')}")

# clean returns but residual still 2% -> needs_review (Cue seq1524)
j = make_job(0.03, faces=0, resid=0.02)
check(j.meta["clean_base_needs_review"] is True
      and j.meta["clean_base_residual_fraction"] > app.HUMAN_SEG_THRESHOLD,
      f"residual high flags review {j.meta.get('clean_base')}")
# residual seg unavailable -> needs_review
j = make_job(0.03, faces=0, resid=None)
check(j.meta["clean_base_needs_review"] is True,
      "residual unverified flags review")

# seg false positive (empty indoor/closeup measured 2.6-8.7%):
# DETR 0 persons -> no clean call, subject preserved
j = make_job(0.087, faces=0, detr=0)
check(len(CALLS) == 0 and j.meta["clean_base_needs_review"] is False
      and j.meta["original_persons_detr"] == 0,
      f"seg FP + DETR 0 skips clean {j.meta.get('clean_base')}")
# Haar face false positive on empty closeup/indoor + DETR 0 -> skip
j = make_job(0.05, faces=2, detr=0)
check(len(CALLS) == 0, "face FP + DETR 0 skips clean")
# DETR unavailable + seg high -> conservative clean
j = make_job(0.03, faces=0, detr=None)
check(len(CALLS) == 1, "DETR unavailable seg-high cleans")

# --- Cue seq1528: small/distant/occluded below 0.5% + propagation ---
check(app.HUMAN_SEG_THRESHOLD == 0.005
      and app.SMALL_SEG_UNVERIFIED_FLOOR == 0.001,
      "threshold params pinned 0.005/0.001")
# distant person seg 0.08% (< floor) but DETR sees 1 -> clean
j = make_job(0.0008, faces=0, detr=1)
check(len(CALLS) == 1, f"distant small person cleans {j.meta.get('clean_base')}")
# occluded person seg 0.3%, DETR 2 -> clean
j = make_job(0.003, faces=0, detr=2)
check(len(CALLS) == 1, "occluded small person cleans")
# boundary seg == threshold, DETR 1 -> clean; DETR 0 -> skip
j = make_job(0.005, faces=0, detr=1)
check(len(CALLS) == 1, "boundary 0.5% + DETR 1 cleans")
j = make_job(0.005, faces=0, detr=0)
check(len(CALLS) == 0, "boundary 0.5% + DETR 0 skips")
# seg 0.2%, DETR unavailable -> needs_review, never silent pass
j = make_job(0.002, faces=0, detr=None)
check(len(CALLS) == 0 and j.meta["clean_base_needs_review"] is True,
      f"small seg DETR-unavail flags review {j.meta.get('clean_base')}")
# seg 0.05% (<= floor), DETR unavailable -> skip
j = make_job(0.0005, faces=0, detr=None)
check(len(CALLS) == 0 and j.meta["clean_base_needs_review"] is False,
      "tiny seg DETR-unavail skips")
# propagation: flag reaches all five slots, demotes done
j = make_job(0.03, faces=0, resid=0.02)
j.meta["clean_base_needs_review"] = True  # mock env skips clean
for s in j.meta["slots"]:
    s["status"] = "done"
j._propagate_clean_base_review()
check(all(s["status"] == "needs_review" for s in j.meta["slots"])
      and all("clean_base_unverified" in s["gate_fails"]
              for s in j.meta["slots"])
      and all(s["clean_base_needs_review"] for s in j.meta["slots"]),
      "clean flag propagates to five slots needs_review")
# zip still allowed (owner seq1508), meta inside carries flag
import zipfile as _zf
for i in range(1, 6):
    Image.new("RGB", (32, 24)).save(os.path.join(j.dir, f"slot{i}.jpg"))
names = _zf.ZipFile(io.BytesIO(j.zip_bytes())).namelist()
check(len([n for n in names if n.endswith(".jpg")]) == 5
      and "meta.json" in names, f"needs_review five still zippable {names}")
# user accept records override and survives re-propagation
j.accept(1)
j._propagate_clean_base_review()
check(j.meta["slots"][0]["status"] == "done"
      and j.meta["slots"][0]["gate_override"]["clean_base_needs_review"]
      and j.meta["slots"][1]["status"] == "needs_review",
      "accept override recorded, not re-demoted")
# UI surface: banner wired to the flag
check("cleanWarn" in app.PAGE and "clean_base_needs_review" in app.PAGE,
      "UI banner shows clean_base_needs_review")
# slot-finish integration: mock slot on unverified base not done
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
j = make_job(0.03, faces=0, resid=0.02)
j.provider_name = "mock"
j.meta["clean_base_needs_review"] = True  # mock skips clean step
j._run_slot(0)
check(j.meta["slots"][0]["status"] == "needs_review"
      and "clean_base_unverified" in j.meta["slots"][0]["gate_fails"],
      f"slot finish demoted {j.meta['slots'][0]['status']} "
      f"{j.meta['slots'][0].get('gate_fails')}")

# Pickle seq1530/Cue seq1531: one seg call fails -> next succeeds,
# no permanent fuse
import types as _types
import numpy as _np
app.HUMAN_SEG_FN = None
app._HUMAN_SEG["failed"] = False
app._HUMAN_SEG["session"] = object()
_state = {"n": 0}
def _fake_remove(img, session=None):
    _state["n"] += 1
    if _state["n"] == 1:
        raise RuntimeError("inference boom")
    out = _np.zeros((img.size[1], img.size[0], 4), dtype=_np.uint8)
    out[:10, :10, 3] = 255
    return out
_fake_rembg = _types.ModuleType("rembg")
_fake_rembg.remove = _fake_remove
_fake_rembg.new_session = lambda name: object()
sys.modules["rembg"] = _fake_rembg
_img = Image.new("RGB", (100, 100), (10, 20, 30))
check(app._human_seg_fraction(_img) is None
      and app._HUMAN_SEG["failed"] is False,
      "seg call failure: None, not fused")
app._HUMAN_SEG["next_retry"] = 0.0  # bounded backoff elapsed (seq1531)
_frac = app._human_seg_fraction(_img)
check(_frac is not None and abs(_frac - 0.01) < 1e-9,
      f"seg recovers after failure frac={_frac}")
app._HUMAN_SEG["session"] = None
del sys.modules["rembg"]

# --- Pickle seq1530 / Cue seq1531: no permanent seg fuse ---
app.HUMAN_SEG_FN = None
app._HUMAN_SEG.update(session=None, failed=False, fail_count=0,
                      next_retry=0.0)
_calls = {"n": 0}
def _flaky(img):
    _calls["n"] += 1
    if _calls["n"] == 1:
        raise RuntimeError("transient inference boom")
    return 0.03
app.HUMAN_SEG_BACKEND_FN = _flaky
_img = Image.new("RGB", (64, 48))
check(app._human_seg_fraction(_img) is None
      and not app._HUMAN_SEG["failed"],
      "transient seg failure returns None, not fused")
check(app._human_seg_fraction(_img) is None and _calls["n"] == 1,
      "bounded backoff: immediate retry not attempted")
app._HUMAN_SEG["next_retry"] = 0.0  # backoff elapsed
check(app._human_seg_fraction(_img) == 0.03
      and app._HUMAN_SEG["fail_count"] == 0,
      "fail-then-success: seg recovers after backoff")
def _no_dep(img):
    _calls["n"] += 1
    raise ImportError("No module named rembg")
app.HUMAN_SEG_BACKEND_FN = _no_dep
_n0 = _calls["n"]
check(app._human_seg_fraction(_img) is None
      and app._HUMAN_SEG["failed"]
      and app._human_seg_fraction(_img) is None
      and _calls["n"] == _n0 + 1,
      "missing dependency cached unavailable")
app.HUMAN_SEG_BACKEND_FN = None
app._HUMAN_SEG.update(session=None, failed=False, fail_count=0,
                      next_retry=0.0)

# --- Cue seq1537: propagation vs accept/redraw race ---
# _propagate_clean_base_review must serialize on _commit_lock
# (the lock accept() and redraw start hold): while the lock is
# held it must not touch slot state; an accept committed inside
# the lock before propagation runs must not be demoted after.
import threading as _th
j = make_job(0.03, faces=0, resid=0.02)
j.meta["clean_base_needs_review"] = True  # mock env skips clean
for s in j.meta["slots"]:
    s["status"] = "needs_review"
_done = _th.Event()
j._commit_lock.acquire()
_t = _th.Thread(target=lambda: (j._propagate_clean_base_review(),
                                _done.set()), daemon=True)
_t.start()
_blocked = not _done.wait(0.5)
# simulate accept() committing under the lock first
j.meta["slots"][0]["status"] = "done"
j.meta["slots"][0]["gate_override"] = {
    "accepted_by": "user", "clean_base_needs_review": True}
j._commit_lock.release()
_finished = _done.wait(5)
_t.join(5)
check(_blocked and _finished
      and j.meta["slots"][0]["status"] == "done"
      and all(s["status"] == "needs_review"
              for s in j.meta["slots"][1:]),
      "propagate serializes on _commit_lock, accept not re-demoted")
# redraw start claimed a slot (running, verdicts cleared) under
# the lock first: propagation must not demote/overwrite running
j = make_job(0.03, faces=0, resid=0.02)
j.meta["clean_base_needs_review"] = True  # mock env skips clean
for s in j.meta["slots"]:
    s["status"] = "done"
_done2 = _th.Event()
j._commit_lock.acquire()
_t2 = _th.Thread(target=lambda: (j._propagate_clean_base_review(),
                                 _done2.set()), daemon=True)
_t2.start()
_blocked2 = not _done2.wait(0.5)
j.meta["slots"][0].pop("gate_override", None)
j.meta["slots"][0]["status"] = "running"
j._commit_lock.release()
_finished2 = _done2.wait(5)
_t2.join(5)
check(_blocked2 and _finished2
      and j.meta["slots"][0]["status"] == "running"
      and all(s["status"] == "needs_review"
              for s in j.meta["slots"][1:]),
      "propagate does not overwrite redraw-claimed running slot")

print("RESULT", "FAIL " + str(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
