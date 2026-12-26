#!/usr/bin/env python3
"""Canonical regression entry: run every test_*.py with the
project venv python (cv2 lives there; system python3 lacks it
and composition-gate assertions then fail for an environment
reason). Exit 0 only if every test exits 0.

Run: python3 run_regressions.py [test_name ...]
"""
import glob
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")
PY = VENV_PY if os.path.exists(VENV_PY) else sys.executable
TIMEOUT = 300


def main():
    names = sys.argv[1:] or sorted(
        os.path.basename(p) for p in glob.glob(
            os.path.join(ROOT, "test_*.py")))
    print(f"interpreter: {PY}")
    failed = []
    for name in names:
        t0 = time.monotonic()
        try:
            r = subprocess.run([PY, os.path.join(ROOT, name)],
                               cwd=ROOT, capture_output=True,
                               text=True, timeout=TIMEOUT)
            code, out = r.returncode, r.stdout + r.stderr
        except subprocess.TimeoutExpired as e:
            code, out = -1, (e.stdout or b"").decode(
                "utf-8", "replace") + f"\nTIMEOUT {TIMEOUT}s"
        dt = time.monotonic() - t0
        last = out.strip().splitlines()[-1] if out.strip() else ""
        print(f"{name} EXIT={code} {dt:.1f}s {last}")
        if code != 0:
            failed.append(name)
            print(out[-3000:])
    print("FAILURES:", failed if failed else "none",
          f"({len(names) - len(failed)}/{len(names)} pass)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
