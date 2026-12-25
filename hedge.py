"""Long-tail hedge (2026-12-25): if a single image call exceeds
hedge_after seconds, fire ONE duplicate; first success wins.
Per batch at most `budget.max_hedges` slots may hedge.
429/5xx anywhere stops all further hedging in the batch.

Pickle seq1201 fixes: re-check results/errors under lock before
claiming a hedge slot (60s-boundary race); when both attempts fail,
surface a 429/5xx error in preference to an ordinary one; bound the
whole slot with max_wait so a hung fn() cannot block forever (the
daemon worker itself cannot be killed and may still finish later).
Default max_wait=660 covers app.py's longest fn timeout (600s)."""
import re
import threading
import time


def is_rate_or_server_error(exc):
    # Prefer a structured HTTP status when the exception carries one
    # (Cue seq1202: string regex alone is brittle).
    for attr in ("status", "status_code", "code"):
        v = getattr(exc, attr, None)
        if isinstance(v, int) and (v == 429 or 500 <= v <= 599):
            return True
    # 只认带 HTTP/status 上下文的码，防 "timeout 500 ms"/"port 500" 误判
    # （共识 seq1434）；本仓 provider 均带结构化 status 或 "HTTP {code}"。
    return bool(re.search(
        r"(?i)(?:^\s*(429|5\d\d)\b|\b(?:http(?:/\d(?:\.\d)?)?|"
        r"status(?:\s*code)?)\b[=:\s]*(429|5\d\d)\b)", str(exc)))


def _pick_error(errors):
    """Prefer a 429/5xx error so callers see the rate-limit signal."""
    for e in errors:
        if is_rate_or_server_error(e):
            return e
    return errors[0]


class HedgeBudget:
    def __init__(self, max_hedges=2):
        self.max_hedges = max_hedges
        self.used = 0
        self.stopped = False
        self.lock = threading.Lock()

    def claim(self):
        with self.lock:
            if self.stopped or self.used >= self.max_hedges:
                return False
            self.used += 1
            return True

    def stop(self):
        with self.lock:
            self.stopped = True


def run_hedged(fn, hedge_after=60.0, budget=None, max_wait=660.0):
    """Run fn(); if still running after hedge_after and budget allows,
    run fn() once more concurrently; return first success.
    Completed slots are delivered by caller as they finish (streaming),
    this only bounds the tail of one slot. Raises TimeoutError if no
    attempt settles within max_wait seconds."""
    budget = budget or HedgeBudget()
    results = []
    errors = []
    done = threading.Event()
    lock = threading.Lock()
    deadline = time.monotonic() + max_wait

    def remaining():
        return deadline - time.monotonic()

    def worker():
        try:
            r = fn()
            with lock:
                if not results:
                    results.append(r)
            done.set()
        except Exception as e:  # noqa: BLE001
            if is_rate_or_server_error(e):
                budget.stop()
            with lock:
                errors.append(e)
            done.set()

    t1 = threading.Thread(target=worker, daemon=True)
    t1.start()
    if done.wait(min(hedge_after, max(0.0, remaining()))):
        with lock:
            if results:
                return results[0]
            raise _pick_error(errors)
    if remaining() <= 0:
        raise TimeoutError(f"hedge slot exceeded max_wait={max_wait}s")
    # 60s-boundary race (Pickle seq1201): t1 may have settled just
    # after wait() timed out; re-check under lock before spending a
    # hedge slot / firing a duplicate.
    # 复核与 claim 同锁（共识 seq1434 竞态）：旧版释放锁后 claim，
    # 窗口内 t1 完成仍会多发。残余窗口仅 fn 已完成但未记录的瞬间，
    # claim 本身原子、max_hedges 上限不破。
    with lock:
        if results:
            return results[0]
        if errors:
            raise _pick_error(errors)
        _claimed = budget.claim()
    # tail: hedge once if budget allows and not stopped by 429/5xx
    if _claimed:
        t2 = threading.Thread(target=worker, daemon=True)
        t2.start()
        # wait for first success, or both to fail, bounded by max_wait
        while True:
            if remaining() <= 0:
                with lock:
                    if results:
                        return results[0]
                    if len(errors) >= 2:
                        raise _pick_error(errors)
                raise TimeoutError(
                    f"hedge slot exceeded max_wait={max_wait}s")
            done.wait(min(0.05, max(0.0, remaining())))
            with lock:
                if results:
                    return results[0]
                if len(errors) >= 2:
                    raise _pick_error(errors)
            done.clear()
            if not t1.is_alive() and not t2.is_alive():
                with lock:
                    if results:
                        return results[0]
                    raise _pick_error(errors)
    # no hedge budget: wait for original, bounded by max_wait
    t1.join(max(0.0, remaining()))
    with lock:
        if results:
            return results[0]
        if errors:
            raise _pick_error(errors)
    raise TimeoutError(f"hedge slot exceeded max_wait={max_wait}s")
