#!/usr/bin/env python3
"""Gate proof: owner seq1508 supersedes Pickle seq1312 -- auto
gates are ALWAYS ON, no page/env/param switch; they only flag
needs_review, never block zip download. One-click accept a
needs_review slot; evidence is kept.
Also: default engine is Agnes, ModelScope never default/preferred
(owner 2026-12-25). No generation, no network.
Run: .venv/bin/python test_gate_switch.py ; exit 0 = all pass."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402
import providers  # noqa: E402
from PIL import Image  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


def make_job(gates):
    d = tempfile.mkdtemp(prefix="pf-gate-")
    job = app.FusionJob("testjob", d, "locked", gates_enabled=gates)
    job.base = Image.new("RGB", (200, 150), (40, 50, 90))  # blue-hour-ish
    for i in range(5):  # identical dark slots: thumbnail gate would fail
        Image.new("RGB", (200, 150), (25, 35, 80)).save(
            os.path.join(d, f"slot{i + 1}.jpg"))
        job.meta["slots"][i]["status"] = "done"
    return job


# gates ON: identical five -> thumbnail demotion to needs_review
job = make_job(True)
job._apply_gates()
check(any(s["status"] == "needs_review" for s in job.meta["slots"]),
      "gates on: identical five demoted needs_review")
check(job.meta["thumbnail_check"]["pass"] is False,
      "gates on: thumbnail_check recorded fail")

# one-click accept: needs_review -> done, evidence preserved
n = next(s["slot_id"] for s in job.meta["slots"]
         if s["status"] == "needs_review")
slot = job.accept(n)
check(slot["status"] == "done", "accept: needs_review -> done")
check(slot.get("gate_override", {}).get("accepted_by") == "user",
      "accept: override recorded")
check("thumbnail_flag" in slot, "accept: gate evidence not erased")
check(job.accept(n)["status"] == "done", "accept: idempotent on done")

# gates OFF: same identical dark five stay done, skipped recorded
job2 = make_job(False)
job2._apply_gates()
check(job2.gates_enabled is True,
      "seq1508 gates always on despite gates_enabled=False")
check(job2.meta["thumbnail_check"].get("pass") is False,
      "seq1508 thumbnail gate still runs")
check(all("face_gate" in s for s in job2.meta["slots"]),
      "seq1508 face gate still recorded")

# env kill-switch
os.environ["PHOTO_FIVE_GATES"] = "0"
try:
    check(make_job(True).gates_enabled is True,
          "seq1508 PHOTO_FIVE_GATES=0 ignored, gates always on")
finally:
    del os.environ["PHOTO_FIVE_GATES"]

# seq1508: gate only reminds -- needs_review still packages, page
# has no switch.
import io as _io2, zipfile as _zf2
_names2 = _zf2.ZipFile(_io2.BytesIO(job2.zip_bytes())).namelist()
check(any(n.endswith(".jpg") for n in _names2),
      "seq1508: needs_review slots still packaged in zip")
check("id=gates" not in app.PAGE and "自动闸常开" in app.PAGE,
      "seq1508: page has no gate switch, says gates always on")

# old ?gates=0 query param: silently ignored, not 400, gates stay
# on (Cue seq1528 regression; HTTP level, mock engine, no quota)
import io as _io3, json as _json3, threading as _th3
import urllib.request as _url3
from http.server import ThreadingHTTPServer as _THS3
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
_srv = _THS3(("127.0.0.1", 0), app.Handler)
_th3.Thread(target=_srv.serve_forever, daemon=True).start()
try:
    _buf = _io3.BytesIO()
    Image.new("RGB", (64, 48), (90, 100, 110)).save(_buf, "PNG")
    _req = _url3.Request(
        f"http://127.0.0.1:{_srv.server_address[1]}"
        "/api/jobs?mode=locked&gates=0",
        data=_buf.getvalue(), method="POST")
    with _url3.urlopen(_req, timeout=30) as _r:
        _meta = _json3.loads(_r.read())
        check(_r.status == 201 and _meta["gates_enabled"] is True,
              "seq1528 ?gates=0 ignored: 201, gates_enabled True")
finally:
    _srv.shutdown()
    del os.environ["PHOTO_FIVE_PROVIDER"]

# default engine Agnes; ModelScope never default/preferred
check(providers.get_provider().name == "agnes",
      "default provider is agnes")
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "app.py")).read()
check('("agnes", "cloudflare")' in src,
      "app auto fallback: agnes, cloudflare only (no modelscope)")
pipe = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "pipeline.py")).read()
check('("agnes", "cloudflare", "modelscope"' in pipe,
      "pipeline pool: agnes first, modelscope third")

# --- Pickle seq1334 regressions ---
import error_rules  # noqa: E402
check(app.THUMB_MIN_PAIR_DIFF == error_rules.THUMB_MIN_PAIR_DIFF == 12.0,
      "thumbnail threshold single source 12.0")
check(error_rules.gate_group([Image.new("RGB", (32, 32), (100, 100, 100)),
                              Image.new("RGB", (32, 32), (109, 109, 109))]),
      "gate_group fails pair diff 9 (<12, old 7.0 would pass)")

def job_with_provider(name):
    os.environ["PHOTO_FIVE_PROVIDER"] = name
    try:
        return make_job(True)
    finally:
        del os.environ["PHOTO_FIVE_PROVIDER"]

check(job_with_provider("modelscope").provider_name == "modelscope",
      "PHOTO_FIVE_PROVIDER=modelscope selects modelscope")
check(job_with_provider("modelscope").meta["provider"] == "modelscope",
      "meta provider reflects env choice")
check(job_with_provider("bogus").provider_name == "agnes",
      "unknown PHOTO_FIVE_PROVIDER falls back to agnes")

# explicit modelscope/cloudflare run direct, never 60s-hedged
_real_hedge, _real_ms, _real_cf = app.run_hedged, app._MS, app._CF
def _no_hedge(*a, **k):
    raise AssertionError("hedge must not wrap modelscope/cloudflare")
class _Fake:
    def __init__(self, *a, **k):
        pass
    def edit(self, base, prompt):
        return Image.new("RGB", base.size, (10, 120, 200))
try:
    app.run_hedged, app._MS, app._CF = _no_hedge, _Fake, _Fake
    for pname in ("modelscope", "cloudflare"):
        j = job_with_provider(pname)
        j._run_slot(0)
        check(j.meta["slots"][0]["status"] in ("done", "needs_review")
              and j.meta["slots"][0]["provider"] == pname
              and "fail_reason" not in j.meta["slots"][0],
              f"{pname} primary runs direct (no hedge)")
finally:
    app.run_hedged, app._MS, app._CF = _real_hedge, _real_ms, _real_cf

# redraw clears stale verdicts; group_gate_fails recomputed
j = job_with_provider("mock")
s0 = j.meta["slots"][0]
s0.update({"fail_reason": "old", "thumbnail_flag": "old",
           "gate_override": {"accepted_by": "user"},
           "gate_fails": ["old"], "face_gate": "fail",
           "status": "needs_review"})
j.redraw(1)
s0 = j.meta["slots"][0]
check("fail_reason" not in s0 and "gate_override" not in s0,
      "redraw clears stale fail_reason/gate_override")
check(s0.get("provider") == "mock", "redraw mock provider recorded")
j._apply_gates()
check(j.meta.get("group_gate_fails"),
      "identical five: group_gate_fails non-empty after gates")
for i, col in enumerate([(255,0,0),(0,255,0),(0,0,255),(255,255,0),(0,255,255)]):
    Image.new("RGB", (200, 150), col).save(os.path.join(j.dir, f"slot{i+1}.jpg"))
    j.meta["slots"][i]["status"] = "done"
    j.meta["slots"][i]["thumbnail_flag"] = "stale"
j._apply_gates()
check(j.meta.get("group_gate_fails") == [],
      "distinct five: group_gate_fails recomputed to []")
check(all("thumbnail_flag" not in s for s in j.meta["slots"]),
      "distinct five: stale thumbnail_flag cleared")

# fallback updates top-level provider_label (Cue seq1336)
j = job_with_provider("agnes")
def _fail_then_ok(name, shot, *a, **k):
    if name == "agnes":
        raise RuntimeError("agnes down")
    return Image.new("RGB", (200, 150), (90, 90, 90))
j._provider_edit = _fail_then_ok
j._run_slot(0)
check(j.meta["slots"][0].get("provider") == "cloudflare",
      "fallback slot provider is cloudflare")
check(j.meta.get("fallback_providers") == ["cloudflare"]
      and "cloudflare" in j.meta["provider_label"],
      "meta provider_label follows actual fallback")
check(j.meta["slots"][0].get("manual_checklist_status") == "pending",
      "manual checklist status pending after generation")
j.meta["slots"][0]["status"] = "needs_review"
j.accept(1)
check(j.meta["slots"][0].get("manual_checklist_status")
      == "accepted_by_user",
      "accept marks manual checklist accepted_by_user")

# --- Cue seq1355: failed redraw must not deliver/gate/zip the old image ---
import io as _io  # noqa: E402
import zipfile as _zf  # noqa: E402
j = job_with_provider("mock")
for i, col in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255),
                         (255, 255, 0), (0, 255, 255)]):
    Image.new("RGB", (200, 150), col).save(os.path.join(j.dir, f"slot{i+1}.jpg"))
    j.meta["slots"][i]["status"] = "done"
j.meta["thumbnail_check"] = {"pass": True}       # previous round verdict
j.meta["group_gate_fails"] = ["old_round_fail"]  # previous round verdict
def _always_fail(name, shot, *a, **k):
    raise RuntimeError("provider down")
j._provider_edit = _always_fail
j.redraw(1)
check(j.meta["slots"][0]["status"] == "failed",
      "failed redraw: slot status failed")
check(not os.path.exists(os.path.join(j.dir, "slot1.jpg")),
      "failed redraw: old slot1.jpg quarantined, not deliverable")
check(os.path.exists(os.path.join(j.dir, "slot1.prev.jpg")),
      "failed redraw: old image kept isolated as slot1.prev.jpg")
_names = _zf.ZipFile(_io.BytesIO(j.zip_bytes())).namelist()
check("slot1.jpg" not in _names and "slot2.jpg" in _names,
      "failed redraw: ZIP excludes failed slot, keeps valid slots")
check(j.meta["thumbnail_check"].get("skipped") == "incomplete five",
      "failed redraw: stale thumbnail_check cleared to skipped")
check(j.meta["group_gate_fails"] == []
      and j.meta.get("group_gate_skipped") == "incomplete five",
      "failed redraw: group gate not computed on old image, stale cleared")
# Even if a stale file reappears for a failed slot, ZIP/gates ignore it.
Image.new("RGB", (200, 150), (255, 0, 0)).save(os.path.join(j.dir, "slot1.jpg"))
_names = _zf.ZipFile(_io.BytesIO(j.zip_bytes())).namelist()
check("slot1.jpg" not in _names,
      "stale file for failed slot: ZIP still excludes it")
j._apply_gates()
check(j.meta["thumbnail_check"].get("skipped") == "incomplete five"
      and j.meta["group_gate_fails"] == [],
      "stale file for failed slot: gates still ignore it")

# --- Cue seq1367: concurrent redraw of the same slot is rejected ---
import glob as _glob  # noqa: E402
import threading as _th  # noqa: E402
j = job_with_provider("mock")
_entered, _release = _th.Event(), _th.Event()
_calls = []
def _blocking(name, shot, *a, **k):
    _calls.append(name)
    _entered.set()
    assert _release.wait(10), "test release timeout"
    return Image.new("RGB", (200, 150), (30, 160, 90))
j._provider_edit = _blocking
_first = _th.Thread(target=j.redraw, args=(1,))
_first.start()
check(_entered.wait(10), "concurrent redraw: first redraw entered provider")
check(j.redraw(1) is False,
      "concurrent redraw: second redraw same slot rejected")
check(j.start_redraw(1) is False,
      "concurrent redraw: start_redraw same slot rejected (HTTP 409 path)")
check(j._run_slot(0) is False,
      "concurrent redraw: direct _run_slot same slot rejected")
check(len(_calls) == 1,
      "concurrent redraw: provider called once, loser touched nothing")
# a different slot is not blocked by slot 1's lock
_other = _th.Thread(target=j.redraw, args=(2,))
_other.start()
_deadline = __import__("time").time() + 10
while len(_calls) < 2 and __import__("time").time() < _deadline:
    __import__("time").sleep(0.02)
check(len(_calls) == 2, "concurrent redraw: different slot runs in parallel")
_release.set()
_first.join(10)
_other.join(10)
check(not _first.is_alive() and not _other.is_alive(),
      "concurrent redraw: both threads finished")
check(j.meta["slots"][0]["status"] in ("done", "needs_review")
      and os.path.exists(os.path.join(j.dir, "slot1.jpg")),
      "concurrent redraw: slot1 landed once, file present")
check(not _glob.glob(os.path.join(j.dir, "*.tmp.jpg")),
      "concurrent redraw: no tmp file left behind")
check("uuid.uuid4().hex" in src and ".tmp.jpg" in src,
      "concurrent redraw: tmp path is unique per attempt")
# lock released after completion: redraw works again
j._provider_edit = lambda name, shot, *a, **k: Image.new(
    "RGB", (200, 150), (200, 30, 30))
check(j.redraw(1) is True, "concurrent redraw: lock released, redraw again ok")


# --- Cue seq1370: cross-slot redraw racing the thumbnail gate ---
# Another slot quarantines its jpg + flips to running while the
# thumbnail gate computes: no exception, no stale-five verdict --
# this round is incomplete five and that redraw re-applies gates.
j = job_with_provider("mock")
for i, col in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255),
                         (255, 255, 0), (0, 255, 255)]):
    Image.new("RGB", (200, 150), col).save(os.path.join(j.dir, f"slot{i+1}.jpg"))
    j.meta["slots"][i]["status"] = "done"
j.meta["thumbnail_check"] = {"pass": True}
j.meta["group_gate_fails"] = ["old_round_fail"]
_real_thumb = app.thumbnail_pair_diffs_images
def _racing_thumb(images):
    # slot5 redraw starts mid-gate: quarantine + running, exactly
    # what _run_slot_locked does before regenerating.
    os.replace(os.path.join(j.dir, "slot5.jpg"),
               os.path.join(j.dir, "slot5.prev.jpg"))
    j.meta["slots"][4]["status"] = "running"
    return _real_thumb(images)
try:
    app.thumbnail_pair_diffs_images = _racing_thumb
    j._apply_gates()  # must not raise
finally:
    app.thumbnail_pair_diffs_images = _real_thumb
check(j.meta["thumbnail_check"].get("skipped") == "incomplete five",
      "cross-slot race: thumbnail verdict skipped incomplete five")
check(j.meta["group_gate_fails"] == []
      and j.meta.get("group_gate_skipped") == "incomplete five",
      "cross-slot race: group gate skipped, stale verdict cleared")
check(all("thumbnail_flag" not in s for s in j.meta["slots"]),
      "cross-slot race: no thumbnail_flag from stale five")
check(all(j.meta["slots"][i]["status"] == "done" for i in range(4))
      and j.meta["slots"][4]["status"] == "running",
      "cross-slot race: valid slots untouched, racing slot left running")
# gate computation itself raising is also incomplete five, not a crash
for i, col in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255),
                         (255, 255, 0), (0, 255, 255)]):
    Image.new("RGB", (200, 150), col).save(os.path.join(j.dir, f"slot{i+1}.jpg"))
    j.meta["slots"][i]["status"] = "done"
def _boom(images):
    raise FileNotFoundError("slot vanished mid-gate")
try:
    app.thumbnail_pair_diffs_images = _boom
    j._apply_gates()  # must not raise
finally:
    app.thumbnail_pair_diffs_images = _real_thumb
check(j.meta["thumbnail_check"].get("skipped") == "incomplete five"
      and j.meta["group_gate_fails"] == [],
      "gate computation failure: incomplete five, no crash, no stale verdict")
# and a clean round right after still judges normally
j._apply_gates()
check(j.meta["thumbnail_check"].get("pass") is True
      and j.meta["group_gate_fails"] == [],
      "after race: clean five gates pass normally")

# --- Cue seq1380: check-then-write window at verdict commit ---
# A redraw starting after _snapshot_fresh() but before the verdict
# writes must not get the old five's verdict written over it:
# revalidation + commit and the redraw start transition are atomic
# under _commit_lock, in both orderings.
import threading as _th2  # noqa: E402
import time as _time2  # noqa: E402

def _distinct_five(job):
    for i, col in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255),
                             (255, 255, 0), (0, 255, 255)]):
        Image.new("RGB", (200, 150), col).save(
            os.path.join(job.dir, f"slot{i+1}.jpg"))
        job.meta["slots"][i]["status"] = "done"

def _blocking_provider(entered, release):
    def _edit(name, shot, *a, **k):
        entered.set()
        assert release.wait(10), "test release timeout"
        return Image.new("RGB", (200, 150), (128, 128, 128))
    return _edit

# ordering A: redraw attempts to start inside the commit window
# (hook runs after revalidation, before writes, holding the lock)
j = job_with_provider("mock")
_distinct_five(j)
_entered, _release = _th2.Event(), _th2.Event()
j._provider_edit = _blocking_provider(_entered, _release)
_attempted = _th2.Event()
_during = {}
def _redraw2():
    _attempted.set()
    j.redraw(2)
def _commit_hook():
    t = _th2.Thread(target=_redraw2)
    t.start()
    _during["thread"] = t
    assert _attempted.wait(10)
    _time2.sleep(0.3)  # let it reach the commit lock and block
    _during["status"] = j.meta["slots"][1]["status"]
    _during["file"] = os.path.exists(os.path.join(j.dir, "slot2.jpg"))
    _during["alive"] = t.is_alive()
j._gate_commit_hook = _commit_hook
j._apply_gates()
j._gate_commit_hook = None
check(_during.get("status") == "done" and _during.get("file")
      and _during.get("alive"),
      "commit window: redraw start blocked until verdict commit lands")
check(_entered.wait(10), "commit window: redraw proceeds after commit")
check(j.meta["slots"][1]["status"] == "running"
      and j.meta["thumbnail_check"].get("skipped") == "incomplete five"
      and "thumbnail_flag" not in j.meta["slots"][1]
      and "face_gate" not in j.meta["slots"][1],
      "commit window: no stale verdict over running slot")
_release.set()
_during["thread"].join(10)
check(not _during["thread"].is_alive()
      and j.meta["slots"][1]["status"] in ("done", "needs_review")
      and j.meta["thumbnail_check"].get("pass") is True,
      "commit window: redraw finish re-applies gates, clean pass")

# ordering B: real redraw starts during gate computation, before commit
j = job_with_provider("mock")
_distinct_five(j)
j.meta["thumbnail_check"] = {"pass": True}
_entered, _release = _th2.Event(), _th2.Event()
j._provider_edit = _blocking_provider(_entered, _release)
_real_thumb2 = app.thumbnail_pair_diffs_images
_holder = {}
def _thumb_starts_redraw(images):
    t = _th2.Thread(target=lambda: j.redraw(5))
    t.start()
    _holder["thread"] = t
    assert _entered.wait(10), "redraw did not start during computation"
    return _real_thumb2(images)
try:
    app.thumbnail_pair_diffs_images = _thumb_starts_redraw
    j._apply_gates()  # must not raise, must not commit stale verdict
finally:
    app.thumbnail_pair_diffs_images = _real_thumb2
check(j.meta["slots"][4]["status"] == "running"
      and j.meta["thumbnail_check"].get("skipped") == "incomplete five"
      and "thumbnail_flag" not in j.meta["slots"][4]
      and "face_gate" not in j.meta["slots"][4],
      "compute window: real redraw start -> incomplete, no stale verdict")
_release.set()
_holder["thread"].join(10)
check(not _holder["thread"].is_alive()
      and j.meta["thumbnail_check"].get("pass") is True,
      "compute window: redraw finish re-applies gates, clean pass")

print("RESULT", "FAIL " + str(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
