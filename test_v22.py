#!/usr/bin/env python3
"""v22 regression: Pickle seq1788 four low-risk items."""
import os, sys, tempfile, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "app.py"), encoding="utf-8").read()
fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)

# 1 poll terminal list includes cancelled
check("poll-cancelled",
      "['done','failed','needs_review','cancelled']" in src)
# 4 dead code gone, live connect-test remains
check("no-if-false", "\n        if False:\n" not in src)
check("connect-test-live", "def _connect_test(self):" in src
      and "return self._connect_test()" in src)
# 2 restore_prev: check inside lock + FileNotFound guard (source shape)
i = src.index("def restore_prev")
seg = src[i:src.index("def zip_bytes", i)]
check("restore-lock-first",
      seg.index("with self._commit_lock:")
      < seg.index('slot["status"] != "failed"'))
check("restore-fnf-guard", "except FileNotFoundError:" in seg)

# 2 behavioural: concurrent double restore -> exactly one wins, no raise
import app as appmod
job = object.__new__(appmod.FusionJob)
job.dir = tempfile.mkdtemp()
job._commit_lock = threading.Lock()
job.meta = {"slots": [{"status": "failed"} for _ in range(5)]}
job._persist_meta = lambda: None
open(os.path.join(job.dir, "slot1.prev.jpg"), "wb").write(b"prev")
results, errors = [], []
def run():
    try:
        results.append(job.restore_prev(1))
    except Exception as e:  # noqa
        errors.append(e)
ths = [threading.Thread(target=run) for _ in range(8)]
[t.start() for t in ths]; [t.join() for t in ths]
check("restore-concurrent-no-raise", not errors)
check("restore-concurrent-one-wins",
      sum(1 for r in results if r is not None) == 1)
check("restore-slot-state",
      job.meta["slots"][0]["status"] == "needs_review"
      and open(os.path.join(job.dir, "slot1.jpg"), "rb").read() == b"prev")
# second call after success returns None, missing prev returns None
check("restore-again-none", job.restore_prev(1) is None)
job.meta["slots"][1]["status"] = "failed"
check("restore-missing-none", job.restore_prev(2) is None)

print("FAILURES", fails)
sys.exit(1 if fails else 0)
