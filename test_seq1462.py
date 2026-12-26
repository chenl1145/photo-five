#!/usr/bin/env python3
"""seq1462 Pickle non-blocking fixes: gates_status transitions all
inside _gates_lock, _is_429 HTTP/status-context only (no bare "429"),
after_rain_item_only drops the empty-rain-boots example.
Run: .venv/bin/python test_seq1462.py"""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402
import fusion_v3 as v3  # noqa: E402

fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


# --- _is_429: structured + HTTP/status context yes, bare 429 no ---
e = Exception("whatever")
e.status = 429
check(app._is_429(e), "structured status=429")
check(app._is_429(Exception("Agnes HTTP 429: rate limited")),
      "HTTP 429 context")
check(app._is_429(Exception("status code: 429")), "status code context")
check(app._is_429(Exception("429 Too Many Requests")), "leading 429")
check(not app._is_429(Exception("timeout after 429 ms")),
      "bare 429 in timeout not rate-limit")
check(not app._is_429(Exception("job 14290 failed")), "14290 not 429")
e2 = Exception("Agnes HTTP 500: boom")
e2.status = 500
check(not app._is_429(e2), "HTTP 500 not 429")

# --- gates_status: concurrent _apply_gates never ends stuck on
# "running" after a finisher set complete/pending ---
d = tempfile.mkdtemp(prefix="pf-seq1462-")
job = app.FusionJob("seq1462", d, "locked")
# gates always on (seq1508): a gate round ends "complete" only
# once all five slots are terminal; mark them so.
for _sl in job.meta["slots"]:
    _sl["status"] = "failed"
orig = job._apply_gates_locked


def slow_locked():
    time.sleep(0.05)
    orig()


job._apply_gates_locked = slow_locked
threads = [threading.Thread(target=job._apply_gates) for _ in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check(job.meta["gates_status"] == "complete",
      f"concurrent gates end complete, not running "
      f"({job.meta['gates_status']})")

# incomplete five still lands pending, not running/complete
job2 = app.FusionJob("seq1462b", tempfile.mkdtemp(prefix="pf-seq1462b-"),
                     "locked")
job2._apply_gates()
check(job2.meta["gates_status"] == "pending",
      f"incomplete five pending ({job2.meta['gates_status']})")

# --- after_rain prompt: no rain-boots example, fits-place guard ---
rain = dict(v3.SHOTS)["after_rain_item_only"]
check("rain boots" not in rain, "after_rain: rain boots example gone")
check("ONLY if it fits this place" in rain,
      "after_rain: ONLY-if-it-fits guard present")
check("never footwear standing empty" in rain,
      "after_rain: empty footwear banned")
check("never zoom out or invent foreground ground" in rain,
      "after_rain: deconflict kept")

print("RESULT", "FAIL " + str(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
